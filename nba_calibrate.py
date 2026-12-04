# -*- coding: utf-8 -*-
"""nba_calibrate — 训练闭环引擎（教练）。

读预测台账 + HF CSV + 盘口历史，分析模型弱点，自动生成校准参数
写入 nba_calibration.json，预测模型下次自动读取。

校准项：
  1. σ 校准：实测残差 σ vs 模型 σ，超容差自动调
  2. 置信度分桶校准：模型 p_home 各桶实际命中率 → 映射表
  3. 信号系数调优：fade/看高/看低各信号实际命中率，低于阈值降权
  4. 市场分歧校准：模型 vs 市场定价分歧大的场
  5. 预测市场信号加权：模型 vs 预测市场分歧
  6. CLV 反馈：CLV 正/负 → 方向系数
"""
from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(BASE, "nba_predictions_log.json")
CALIB_FILE = os.path.join(BASE, "nba_calibration.json")


def _norm_cdf(x, sd=14.0):
    """正态 CDF 近似"""
    return 0.5 * (1 + math.erf(x / (sd * math.sqrt(2))))


def calibrate() -> dict:
    """读台账，分析，生成校准参数。"""
    led = json.load(open(LEDGER, encoding="utf-8"))
    scored = [r for r in led if r.get("scored")]
    if not scored:
        return {"error": "no scored games"}

    total = len(scored)
    n_ge = sum(1 for r in scored if r["p_home"] >= 50)
    n_lt = total - n_ge
    hits = sum(1 for r in scored if r["hit"])
    errs = [abs(r["err"]) for r in scored if r.get("err") is not None]
    sd_std = math.sqrt(sum((e - sum(errs)/len(errs))**2 for e in errs) / max(1, len(errs)-1)) if len(errs) > 1 else 14.0

    calib = {
        "asof": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "n_total": total,
        "n_hits": hits,
        "hit_rate": round(hits / total, 3) if total else None,
        "sigma_measured": round(sd_std, 2),
        "sigma_model": 14.0,
        "sigma_adjusted": 14.0,
        "confidence_buckets": {},
        "signal_tuning": {},
        "market_divergence": {},
        "poly_signal_weight": 1.0,
        "clv_feedback": {},
    }

    # ---- 1. σ 校准 ----
    calib["sigma_adjusted"] = round(sd_std, 1) if 12.0 <= sd_std <= 16.0 else 14.0

    # ---- 2. 置信度分桶校准 ----
    # 模型 p_home 各桶实际命中率 vs 模型预测命中率
    buckets = defaultdict(lambda: [0, 0])  # bucket → [实际命中, 总数]
    for r in scored:
        p = r.get("p_home", 50)
        b = min(4, max(0, int((p - 50) / 10)))
        buckets[b][1] += 1
        if r.get("hit"):
            buckets[b][0] += 1
    for b in sorted(buckets):
        h, n = buckets[b]
        model_prob = 0.5 + b * 0.1  # 50-60%, 60-70%, ...
        actual_rate = h / n if n else 0
        calib["confidence_buckets"][f"{model_prob:.0%}-{model_prob+0.1:.0%}"] = {
            "model_prob": round(model_prob, 3),
            "actual_rate": round(actual_rate, 3),
            "n": n,
            "calibration_factor": round(actual_rate / model_prob, 3) if model_prob > 0 else 1.0,
        }

    # ---- 3. 信号系数调优 ----
    # fade / 看高 / 看低 各信号实际命中率
    sig_stats = defaultdict(lambda: [0, 0])
    for r in scored:
        sig = r.get("sig", "")
        if not sig:
            continue
        # 判定信号方向命中
        actual = r.get("actual_margin", 0)
        mkt = r.get("mkt_spread")
        if mkt is None:
            continue
        line_margin = -float(mkt)
        cover_home = actual > line_margin
        if sig == "fade":
            hit = not cover_home  # fade = 看低主队
        elif sig == "fade_home":
            hit = cover_home
        else:
            hit = (r.get("hit", False))
        sig_stats[sig][1] += 1
        if hit:
            sig_stats[sig][0] += 1
    for sig, (h, n) in sig_stats.items():
        rate = h / n if n else 0
        # 低于 55% 降权，高于 70% 加权
        if n >= 5:
            if rate < 0.55:
                weight = round(max(0.5, rate / 0.55), 2)  # 降权
            elif rate >= 0.70:
                weight = round(min(1.3, rate / 0.65), 2)  # 加权
            else:
                weight = 1.0
        else:
            weight = 1.0
        calib["signal_tuning"][sig] = {
            "hit": h, "n": n, "rate": round(rate, 3), "weight": weight,
        }

    # ---- 4. 市场分歧校准 ----
    # 模型 margin vs 市场让分线的分歧
    div_buckets = defaultdict(lambda: [0, 0])
    for r in scored:
        mkt = r.get("mkt_spread")
        if mkt is None:
            continue
        model_margin = r.get("margin", 0)
        div = model_margin - (-float(mkt))  # 模型 margin - 市场 margin
        b = min(3, max(0, int((abs(div) - 1) / 3)))  # 0-3, 3-6, 6+ 分分歧
        div_buckets[b][1] += 1
        if r.get("hit"):
            div_buckets[b][0] += 1
    for b in sorted(div_buckets):
        h, n = div_buckets[b]
        calib["market_divergence"][f"div_{b}"] = {
            "hit": h, "n": n, "rate": round(h / n, 3) if n else 0,
        }

    # ---- 5. 预测市场信号加权 ----
    # 从 nba_volume_bridge 拉预测市场数据，对比模型
    try:
        from nba_volume_bridge import fetch_volume_data, volume_features_for_game
        vol_data = fetch_volume_data()
        poly_games = 0
        poly_agree = 0
        for r in scored:
            gd = r.get("game_date", "")
            vf = volume_features_for_game(r["away"], r["home"], gd, vol_data)
            if not vf:
                continue
            poly_games += 1
            poly_home = vf.get("poly_home_prob")
            model_home = r.get("p_home", 50) / 100
            if poly_home is not None and abs(poly_home - model_home) >= 0.05:
                # 分歧 ≥5%：看谁对
                actual_home = 1 if r.get("actual_margin", 0) > 0 else 0
                if (poly_home >= 0.5) == actual_home:
                    poly_agree += 1
        if poly_games >= 5:
            poly_rate = poly_agree / poly_games
            # 预测市场在分歧场更准 → 加权
            calib["poly_signal_weight"] = round(
                min(1.3, max(0.8, poly_rate / 0.55)), 2) if poly_rate >= 0.55 else 1.0
            calib["poly_signal_detail"] = {
                "games": poly_games, "agree": poly_agree,
                "rate": round(poly_rate, 3),
            }
    except Exception:
        pass

    # ---- 6. CLV 反馈 ----
    # CLV 正 = 市场最终同意模型方向 → 模型方向系数可加权
    try:
        evo = json.load(open(os.path.join(BASE, "nba_evolution_log.json"), encoding="utf-8"))
        clv = evo.get("clv", {})
        clv_shadow = evo.get("clv_shadow", {})
        spread_avg = (clv.get("spread_avg") or clv_shadow.get("spread_avg") or 0)
        if spread_avg > 0.5:
            calib["clv_feedback"] = {"direction_weight": round(min(1.2, 1 + spread_avg * 0.1), 2)}
        elif spread_avg < -0.5:
            calib["clv_feedback"] = {"direction_weight": round(max(0.8, 1 + spread_avg * 0.1), 2)}
        else:
            calib["clv_feedback"] = {"direction_weight": 1.0}
    except Exception:
        pass

    # ---- 7. 多源赔率融合调权 (P1) ----
    try:
        from nba_odds_fusion import calibrate_weights
        calibrate_weights()
    except Exception:
        pass

    return calib


def save_calib(calib: dict) -> str:
    """写入校准参数文件"""
    with open(CALIB_FILE, "w", encoding="utf-8") as f:
        json.dump(calib, f, ensure_ascii=False, indent=2)
    return CALIB_FILE


def main():
    calib = calibrate()
    path = save_calib(calib)
    print(f"[calibrate] {calib['n_total']} 场 → {path}")
    print(f"  σ: {calib['sigma_model']} → {calib['sigma_adjusted']}")
    print(f"  置信度分桶: {len(calib['confidence_buckets'])} 桶")
    print(f"  信号调优: {len(calib['signal_tuning'])} 信号")
    print(f"  预测市场权重: {calib['poly_signal_weight']}")
    print(f"  CLV 方向权重: {calib['clv_feedback'].get('direction_weight', 1.0)}")


if __name__ == "__main__":
    main()
