# -*- coding: utf-8 -*-
"""nba_odds_fusion — 多源赔率融合（竞彩 + DK + 预测市场）。

三源共识加权：
  1. 竞彩（500网）: odds_home/odds_away → fair_two_way
  2. DK（ESPN）: ml_home/ml_away（美式赔率）→ 欧赔 → fair_two_way
  3. 预测市场（nba-volume）: poly_home_prob/poly_away_prob（已有隐含概率）

权重：初始等权 1/3，校准引擎根据各源历史命中率自动调权。
融合概率 = w_jc × p_jc + w_dk × p_dk + w_poly × p_poly
"""
from __future__ import annotations

import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
JC_FILE = os.path.join(BASE, "nba_jc_odds.json")
DK_FILE = os.path.join(BASE, "nba_odds_history.json")
WEIGHTS_FILE = os.path.join(BASE, "nba_fusion_weights.json")


def fair_two_way(o1, o2):
    """两个欧赔 → 公平概率（去水）"""
    i1, i2 = 1.0 / o1, 1.0 / o2
    return i1 / (i1 + i2)


def _dec_american(ml):
    """美式赔率 → 欧赔"""
    a = float(str(ml).replace("+", ""))
    return (1 + a / 100) if a > 0 else (1 + 100 / abs(a))


def load_weights():
    """读融合权重（校准引擎自动调权），默认等权 1/3"""
    try:
        w = json.load(open(WEIGHTS_FILE, encoding="utf-8"))
        return w.get("weights", {"jc": 0.333, "dk": 0.333, "poly": 0.334})
    except Exception:
        return {"jc": 0.333, "dk": 0.333, "poly": 0.334}


def save_weights(w, extra=None):
    payload = {"weights": w,
               "asof": __import__("datetime").datetime.now().strftime("%Y-%m-%d")}
    if extra:
        payload.update(extra)
    tmp = WEIGHTS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, WEIGHTS_FILE)


def jc_fair_prob(date, home_en, away_en):
    """竞彩公平概率（500网）。

    注意：竞彩挂盘用北京比赛日（美东+1），台账用美东日期。
    匹配时尝试 date 和 date+1 两个日期。
    竞彩用中文简称（76人/老鹰），台账映射出全名（费城76人/亚特兰大老鹰），需简称匹配。
    """
    if not os.path.exists(JC_FILE):
        return None
    from nba_predict import TEAM_CN
    home_cn = TEAM_CN.get(home_en, home_en)
    away_cn = TEAM_CN.get(away_en, away_en)
    # 竞彩简称映射（全名→简称）
    SHORT = {
        "费城76人": "76人", "亚特兰大老鹰": "老鹰", "圣安东尼奥马刺": "马刺",
        "达拉斯独行侠": "独行侠", "波士顿凯尔特人": "凯尔特人", "布鲁克林篮网": "篮网",
        "夏洛特黄蜂": "黄蜂", "芝加哥公牛": "公牛", "克利夫兰骑士": "骑士",
        "丹佛掘金": "掘金", "底特律活塞": "活塞", "金州勇士": "勇士",
        "休斯顿火箭": "火箭", "印第安纳步行者": "步行者", "洛杉矶快船": "快船",
        "洛杉矶湖人": "湖人", "孟菲斯灰熊": "灰熊", "迈阿密热火": "热火",
        "密尔沃基雄鹿": "雄鹿", "明尼苏达森林狼": "森林狼", "新奥尔良鹈鹕": "鹈鹕",
        "纽约尼克斯": "尼克斯", "俄克拉荷马雷霆": "雷霆", "奥兰多魔术": "魔术",
        "菲尼克斯太阳": "太阳", "波特兰开拓者": "开拓者", "萨克拉门托国王": "国王",
        "多伦多猛龙": "猛龙", "犹他爵士": "爵士", "华盛顿奇才": "奇才",
    }
    away_short = SHORT.get(away_cn, away_cn)
    home_short = SHORT.get(home_cn, home_cn)
    from datetime import datetime, timedelta
    try:
        d0 = datetime.strptime(date, "%Y-%m-%d")
        dates_to_try = [date, (d0 + timedelta(days=1)).strftime("%Y-%m-%d")]
    except Exception:
        dates_to_try = [date]
    jc = json.load(open(JC_FILE, encoding="utf-8"))
    for gdate in dates_to_try:
        for entry in jc:
            for g in entry.get("games", []):
                if g.get("date") != gdate:
                    continue
                if g.get("home_cn") == home_short and g.get("away_cn") == away_short:
                    o_h = float(g.get("odds_home") or 0)
                    o_a = float(g.get("odds_away") or 0)
                    if o_h > 0 and o_a > 0:
                        return fair_two_way(o_h, o_a)
    return None


def dk_fair_prob(date, home_en, away_en):
    """DK 公平概率（ESPN odds_history）"""
    if not os.path.exists(DK_FILE):
        return None
    hist = json.load(open(DK_FILE, encoding="utf-8"))
    for h in hist:
        if h.get("game_date") != date:
            continue
        hn = str(h.get("home", "")).strip()
        an = str(h.get("away", "")).strip()
        if hn == home_en and an == away_en:
            mlh = h.get("ml_home")
            mla = h.get("ml_away")
            try:
                ah = _dec_american(mlh)
                aa = _dec_american(mla)
                return fair_two_way(ah, aa)
            except Exception:
                pass
    return None


def poly_fair_prob(date, home_en, away_en):
    """预测市场公平概率（nba-volume）。

    返回 (prob, vol_signal) 或 (None, None)。
    prob: 预测市场隐含概率（断价时 None）
    vol_signal: 成交量辅助信号 {"volume_ratio":, "pregame_volume":, "active": bool}
               —— 即使断价，成交量仍可作为"市场分歧度"辅助特征。
    """
    try:
        from nba_volume_bridge import fetch_volume_data, volume_features_for_game
        vol_data = fetch_volume_data()
        vf = volume_features_for_game(away_en, home_en, date, vol_data)
        if vf:
            prob = vf.get("poly_home_prob")
            vol_sig = {
                "volume_ratio": vf.get("volume_ratio"),
                "pregame_volume": vf.get("pregame_volume"),
                "active": vf.get("pregame_volume", 0) > 0,
            }
            return prob, vol_sig
    except Exception:
        pass
    return None, None


def fuse_prob(date, home_en, away_en):
    """三源融合 → 主队公平概率。

    返回 dict: {fused, sources, weights, src_status} 或 None。
    源缺失时自动降级（少源重归一化），src_status 如实标注各源可用性——
    预测市场断价期间 poly 会标 "断价"，简报显示"双源融合"而非假装三源。
    """
    w = load_weights()
    sources = {}
    status = {}
    p_jc = jc_fair_prob(date, home_en, away_en)
    p_dk = dk_fair_prob(date, home_en, away_en)
    p_poly, vol_sig = poly_fair_prob(date, home_en, away_en)

    status["jc"] = "可用" if p_jc is not None else "无数据"
    status["dk"] = "可用" if p_dk is not None else "无数据"
    status["poly"] = "可用" if p_poly is not None else "断价(成交量辅助)"

    if p_jc is not None:
        sources["jc"] = p_jc
    if p_dk is not None:
        sources["dk"] = p_dk
    if p_poly is not None:
        sources["poly"] = p_poly

    if not sources:
        return None

    # 加权融合（只用有数据的源，重新归一化权重）
    total_w = sum(w[k] for k in sources)
    fused = sum(w[k] * sources[k] for k in sources) / total_w

    return {
        "fused": round(fused, 4),
        "sources": {k: round(v, 4) for k, v in sources.items()},
        "weights": {k: round(w[k] / total_w, 3) for k in sources},
        "src_status": status,
        "poly_volume": vol_sig,
    }


def calibrate_weights():
    """根据各源历史命中率调权（校准引擎调用）。

    读预测台账，对每个有赔率源的已结算场次，算各源方向命中率，
    命中率高的源加权，低的降权。
    """
    try:
        led = json.load(open(os.path.join(BASE, "nba_predictions_log.json"), encoding="utf-8"))
    except Exception:
        return

    scored = [r for r in led if r.get("scored") and r.get("actual_margin") is not None]
    if len(scored) < 20:
        print(f"[fusion] 样本不足 ({len(scored)}), 跳过调权")
        return

    # 各源方向命中统计
    stats = {"jc": [0, 0], "dk": [0, 0], "poly": [0, 0]}
    for r in scored:
        date = r.get("game_date", "")
        home, away = r["home"], r["away"]
        actual_home_win = r["actual_margin"] > 0

        for src, func in (("jc", jc_fair_prob), ("dk", dk_fair_prob)):
            p = func(date, home, away)
            if p is not None:
                predicted_home = p >= 0.5
                stats[src][1] += 1
                if predicted_home == actual_home_win:
                    stats[src][0] += 1
        # poly: 新签名返回 (prob, vol_sig)
        p_poly, _ = poly_fair_prob(date, home, away)
        if p_poly is not None:
            predicted_home = p_poly >= 0.5
            stats["poly"][1] += 1
            if predicted_home == actual_home_win:
                stats["poly"][0] += 1

    # 2026-12 审计: 小样本不直接比例调权。
    # 先向 0.5 收缩 (prior=25 场), n<30 的源退回等权; 再夹在 [0.15, 0.50]。
    PRIOR_N, PRIOR_P = 25.0, 0.5
    shrunk = {}
    for k, (h, n) in stats.items():
        if n < 30:
            shrunk[k] = 0.5
        else:
            shrunk[k] = (h + PRIOR_N * PRIOR_P) / (n + PRIOR_N)
    total = sum(shrunk.values()) or 1.0
    new_w = {k: max(0.15, min(0.50, v / total)) for k, v in shrunk.items()}
    s = sum(new_w.values()) or 1.0
    new_w = {k: v / s for k, v in new_w.items()}

    old_w = load_weights()
    save_weights(new_w, extra={"sources": {k: {"hits": v[0], "n": v[1],
                                               "shrunk_rate": round(shrunk[k], 4)}
                                    for k, v in stats.items()}})
    print(f"[fusion] 权重调优(收缩): 竞彩{old_w.get('jc',0):.0%}→{new_w['jc']:.0%} "
          f"DK{old_w.get('dk',0):.0%}→{new_w['dk']:.0%} "
          f"预测市场{old_w.get('poly',0):.0%}→{new_w['poly']:.0%}")
    for k, v in stats.items():
        if v[1] > 0:
            print(f"  {k}: {v[0]}/{v[1]} = {100*v[0]/v[1]:.0f}% "
                  f"(shrunk {shrunk[k]:.3f}, n={v[1]})")


if __name__ == "__main__":
    calibrate_weights()
