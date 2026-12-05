# -*- coding: utf-8 -*-
"""nba_calibrate — 训练闭环引擎 (v2, 2026-12 审计后重构)

核心变化:
  1. 只读台账 raw 概率 (p_home_raw / p_home), 不再读已校准值做二次拟合。
  2. 校准方法 = nba_calibration 的单层单调等渗 (分箱 + 收缩 + PAVA), 不写乘子表。
  3. sigma 用残差标准差 sqrt(sum(e^2)/(n-1)), 不再把 SD(|e|) 误标成 sigma。
  4. 所有分桶输出 n + Wilson 95% CI; n<80 只报进度, 不产生可生效校准。
  5. 信号/分歧校准用让分覆盖口径 (actual_margin > -mkt_spread), 不用独赢 hit。

用法:
  python nba_calibrate.py
  python nba_calibrate.py --ledger path.json --out nba_calibration.json --report
"""
from __future__ import annotations

import argparse
import json
import math
import os
from collections import defaultdict
from datetime import datetime

import nba_calibration as C

BASE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(BASE, "nba_predictions_log.json")
CALIB_FILE = os.path.join(BASE, "nba_calibration.json")
REPORT_FILE = os.path.join(BASE, "nba_calibration_report.md")


def _wilson(h, n, z=1.96):
    if n <= 0:
        return (None, None)
    p = h / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - r), min(1.0, c + r))


def _pct(x):
    return "—" if x is None else f"{x:.1%}"


def _raw_p(e):
    """台账 raw 概率; 兼容旧账 (p_home_raw 优先)."""
    x = e.get("p_home_raw")
    if x is None:
        x = e.get("p_home")
    if x is None:
        return None
    x = float(x)
    return x / 100.0 if x > 1.0 else x


def _cover(e):
    """让分覆盖: 主队覆盖 = actual_margin > -mkt_spread; 平线=None."""
    am = e.get("actual_margin")
    line = e.get("mkt_spread")
    if am is None or line is None:
        return None
    return float(am) > -float(line)


def _settle_ml(e):
    p = _raw_p(e)
    am = e.get("actual_margin")
    if p is None or am is None:
        return None
    return (p >= 0.5) == (float(am) > 0)


def calibrate(ledger_path=LEDGER, out_path=CALIB_FILE, min_n=80):
    with open(ledger_path, encoding="utf-8") as f:
        led = json.load(f)
    scored = [e for e in led if e.get("scored") and e.get("actual_margin") is not None]
    n = len(scored)
    if not scored:
        return {"error": "no scored games", "n": 0}

    # ---- 1. 残差 sigma: 正确公式 + 稳健 MAD ----
    errs = [float(e["err"]) for e in scored if e.get("err") is not None]
    if not errs:
        errs = [float(e["actual_margin"]) - float(e.get("margin") or 0) for e in scored]
    mean_e = sum(errs) / len(errs)
    sigma = math.sqrt(sum((x - mean_e) ** 2 for x in errs) / max(1, len(errs) - 1))
    abs_e = sorted(abs(x) for x in errs)
    med_abs = abs_e[len(abs_e) // 2] if abs_e else 0.0
    mad_sigma = 1.4826 * med_abs

    # ---- 2. 单层校准器 ----
    cal = C.fit_from_ledger(scored, min_n=min_n,
                            source="nba_calibrate: raw p_home")
    C.save(cal, out_path)

    # ---- 3. 诊断分桶: 主队胜率校准 (p_home vs 主队赢) ----
    buckets = defaultdict(lambda: [0, 0])
    for e in scored:
        p = _raw_p(e)
        if p is None:
            continue
        b = min(4, max(0, int((p - 0.5) / 0.1)))
        buckets[b][1] += 1
        if float(e["actual_margin"]) > 0:
            buckets[b][0] += 1
    conf = {}
    for b in sorted(buckets):
        h, m = buckets[b]
        lo, hi = 0.5 + b * 0.1, 0.5 + (b + 1) * 0.1
        wl, wh = _wilson(h, m)
        conf[f"{lo:.0%}-{hi:.0%}"] = {
            "n": m, "hits": h, "actual_rate": round(h / m, 4) if m else None,
            "wilson_low": None if wl is None else round(wl, 4),
            "wilson_high": None if wh is None else round(wh, 4),
            "calibrated": round(cal.apply((lo + hi) / 2), 4),
        }

    # ---- 4. 选边校准: p_side = max(p,1-p), 实际=选边是否赢 ----
    side = defaultdict(lambda: [0, 0])
    for e in scored:
        p = _raw_p(e)
        if p is None:
            continue
        s = max(p, 1 - p)
        b = min(4, max(0, int((s - 0.5) / 0.1)))
        side[b][1] += 1
        if _settle_ml(e):
            side[b][0] += 1
    pick_conf = {}
    for b in sorted(side):
        h, m = side[b]
        lo, hi = 0.5 + b * 0.1, 0.5 + (b + 1) * 0.1
        wl, wh = _wilson(h, m)
        pick_conf[f"{lo:.0%}-{hi:.0%}"] = {
            "n": m, "hits": h, "actual_rate": round(h / m, 4) if m else None,
            "wilson_low": None if wl is None else round(wl, 4),
            "wilson_high": None if wh is None else round(wh, 4),
        }

    # ---- 5. 信号兑现: 让分覆盖口径 ----
    sig_stats = defaultdict(lambda: [0, 0])
    for e in scored:
        sig = e.get("sig") or ""
        cov = _cover(e)
        if not sig or cov is None:
            continue
        if sig == "fade":          # 看低主队 -> 客队覆盖
            hit = not cov
        elif sig == "fade_home":   # 看高主队 -> 主队覆盖
            hit = cov
        else:
            continue
        sig_stats[sig][1] += 1
        if hit:
            sig_stats[sig][0] += 1
    signal_tuning = {}
    for sig, (h, m) in sig_stats.items():
        wl, wh = _wilson(h, m)
        signal_tuning[sig] = {
            "hit": h, "n": m, "rate": round(h / m, 4) if m else None,
            "wilson_low": None if wl is None else round(wl, 4),
            "wilson_high": None if wh is None else round(wh, 4),
            "weight": 1.0,  # 不再自动改模型系数; 仅诊断, 变更须人工确认
        }

    # ---- 6. 市场分歧 vs 让分覆盖 (修正原 hit 混用) ----
    div = defaultdict(lambda: [0, 0])
    for e in scored:
        line = e.get("mkt_spread")
        am = e.get("actual_margin")
        if line is None or am is None:
            continue
        d = float(e.get("margin") or 0) - (-float(line))
        b = min(3, max(0, int((abs(d) - 1) / 3)))
        cov = float(am) > -float(line)
        # 看模型方向: 模型看主队则取主队覆盖, 否则客队覆盖
        model_home = float(e.get("margin") or 0) >= 0
        hit = cov if model_home else (not cov)
        div[b][1] += 1
        if hit:
            div[b][0] += 1
    divergence = {}
    for b in sorted(div):
        h, m = div[b]
        divergence[f"div_{b}"] = {"hit": h, "n": m, "rate": round(h / m, 4) if m else None}

    # ---- 7. 预测市场信号 (收缩) ----
    poly = {"weight": 1.0, "games": 0, "agree": 0, "rate": None}
    try:
        from nba_volume_bridge import fetch_volume_data, volume_features_for_game
        vol = fetch_volume_data()
        games = agree = 0
        for e in scored:
            vf = volume_features_for_game(e.get("away", ""), e.get("home", ""),
                                          e.get("game_date", ""), vol)
            if not vf or vf.get("poly_home_prob") is None:
                continue
            games += 1
            actual_home = float(e["actual_margin"]) > 0
            if (vf["poly_home_prob"] >= 0.5) == actual_home:
                agree += 1
        if games >= 30:
            rate = agree / games
            # 向 0.5 收缩; 低于 0.5 降权但不低于 0.8
            shrunk = (agree + 15.0) / (games + 30.0)
            poly = {"weight": round(max(0.8, min(1.2, 1 + (shrunk - 0.5))), 2),
                    "games": games, "agree": agree, "rate": round(rate, 4),
                    "shrunk_rate": round(shrunk, 4)}
    except Exception:
        pass

    # ---- 8. CLV 反馈 (保持只读) ----
    clv = {"direction_weight": 1.0}
    try:
        evo = json.load(open(os.path.join(BASE, "nba_evolution_log.json"), encoding="utf-8"))
        spread_avg = (evo.get("clv", {}) or {}).get("spread_avg") or \
                     (evo.get("clv_shadow", {}) or {}).get("spread_avg") or 0
        if abs(spread_avg) > 0.5:
            clv = {"direction_weight": round(max(0.8, min(1.2, 1 + spread_avg * 0.1)), 2),
                   "spread_avg": round(spread_avg, 3)}
    except Exception:
        pass

    # ---- 9. 多源融合权重 (带收缩) ----
    try:
        from nba_odds_fusion import calibrate_weights
        calibrate_weights()
    except Exception:
        pass

    return {
        "version": 2,
        "asof": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "n_total": n,
        "n_hits": sum(1 for e in scored if _settle_ml(e)),
        "hit_rate": round(sum(1 for e in scored if _settle_ml(e)) / n, 4),
        "sigma_residual": round(sigma, 3),
        "sigma_mad": round(mad_sigma, 3),
        "sigma_model": 14.0,
        "sigma_note": "residual std of signed err; not SD(|err|)",
        "calibration": {
            "method": cal.method, "n": cal.n, "note": cal.note,
            "ece_before": cal.metrics.get("ece_before"),
            "ece_after": cal.metrics.get("ece_after"),
            "brier_before": cal.metrics.get("brier_before"),
            "brier_after": cal.metrics.get("brier_after"),
            "logloss_before": cal.metrics.get("logloss_before"),
            "logloss_after": cal.metrics.get("logloss_after"),
            "knots": cal.knots,
        },
        "confidence_buckets": conf,
        "pick_confidence_buckets": pick_conf,
        "signal_tuning": signal_tuning,
        "market_divergence": divergence,
        "poly_signal_weight": poly.get("weight", 1.0),
        "poly_signal_detail": poly,
        "clv_feedback": clv,
    }


def write_report(calib, path=REPORT_FILE):
    lines = [f"# NBA 校准报告 · {calib.get('asof', '')}", "",
             f"- 台账已结算: **{calib.get('n_total', 0)}** 场",
             f"- 独赢方向命中: **{calib.get('n_hits', 0)}/{calib.get('n_total', 0)}** "
             f"({_pct(calib.get('hit_rate'))})",
             f"- 残差 σ: **{calib.get('sigma_residual')}** (MAD σ {calib.get('sigma_mad')})",
             f"- 校准方法: `{calib.get('calibration', {}).get('method')}` "
             f"(n={calib.get('calibration', {}).get('n')})", "",
             "## 校准前后", "",
             "| 指标 | 校准前 | 校准后 |", "|---|---|---|"]
    c = calib.get("calibration", {})
    for k in ("ece", "brier", "logloss"):
        lines.append(f"| {k.upper()} | {c.get(k + '_before')} | {c.get(k + '_after')} |")
    lines += ["", "## 置信度分桶 (主队胜率)", "",
              "| 桶 | n | 命中 | 实际 | 95% CI | 校准后 |", "|---|---|---|---|---|---|"]
    for k, v in (calib.get("confidence_buckets") or {}).items():
        ci = f"{_pct(v.get('wilson_low'))}–{_pct(v.get('wilson_high'))}"
        lines.append(f"| {k} | {v.get('n')} | {v.get('hits')} | {_pct(v.get('actual_rate'))} | {ci} | {v.get('calibrated')} |")
    lines += ["", "## 信号兑现 (让分覆盖口径)", "",
              "| 信号 | n | 命中 | 兑现率 | 95% CI |", "|---|---|---|---|---|"]
    for k, v in (calib.get("signal_tuning") or {}).items():
        ci = f"{_pct(v.get('wilson_low'))}–{_pct(v.get('wilson_high'))}"
        lines.append(f"| {k} | {v.get('n')} | {v.get('hit')} | {_pct(v.get('rate'))} | {ci} |")
    lines += ["", "## 边界", "",
              "- 本报告只描述样本内校准，不证明可实现收益。",
              "- n<80 时校准器为 identity；禁止用分桶数字直接改模型系数。",
              "- 任何参数变更须人工确认并留档。", ""]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    return path


def main():
    ap = argparse.ArgumentParser(description="NBA 训练闭环校准 (单层/单调/可审计)")
    ap.add_argument("--ledger", default=LEDGER)
    ap.add_argument("--out", default=CALIB_FILE)
    ap.add_argument("--min-n", type=int, default=80)
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    try:
        calib = calibrate(a.ledger, a.out, a.min_n)
    except FileNotFoundError:
        print(f"[calibrate] 台账不存在: {a.ledger}")
        return 1
    if calib.get("error"):
        print(f"[calibrate] {calib['error']}")
        return 1
    print(f"[calibrate] n={calib['n_total']} → {a.out}")
    print(f"  σ_residual={calib['sigma_residual']} (MAD {calib['sigma_mad']})")
    print(f"  calibration={calib['calibration']['method']} "
          f"(n={calib['calibration']['n']})")
    print(f"  ECE {calib['calibration']['ece_before']} → {calib['calibration']['ece_after']}")
    if a.report:
        print(f"  report → {write_report(calib, REPORT_FILE)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
