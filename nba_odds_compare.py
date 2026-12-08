# -*- coding: utf-8 -*-
"""nba_odds_compare — 三源赔率比对模块（竞彩 vs DraftKings vs 预测市场）。

核心问题：竞彩赔率是便宜还是贵？
口径（与足球错价捕捉同源）：
  p_market = DK 去水概率 与 预测市场概率 的平均（不含竞彩自身，作为外部市场共识）
  edge = 竞彩赔率 × p_market
  edge ≥ 1.05  → 竞彩便宜 💰（外部市场认为该方向更可能赢，竞彩却给高价）
  edge ≤ 0.95  → 竞彩明显贵 ✗（回避，去别家或不下）
  0.95 ~ 1.05 → 平价 ○（观望，无错价）

数据源（全部已归档，纯读取无网络依赖兜底）：
  竞彩: nba_jc_odds.json（500网快照，北京比赛日=美东+1）
  DK:   nba_odds_history.json（ESPN 归档，美东日期）
  poly: nba_volume_bridge.fetch_volume_data()（网络，失败静默降级）
"""
from __future__ import annotations

import json, os
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
JC_FILE = os.path.join(BASE, "nba_jc_odds.json")
DK_FILE = os.path.join(BASE, "nba_odds_history.json")
OUT_FILE = os.path.join(BASE, "nba_odds_compare.json")

CN2EN = {
    "老鹰": "Atlanta Hawks", "凯尔特人": "Boston Celtics", "篮网": "Brooklyn Nets",
    "黄蜂": "Charlotte Hornets", "公牛": "Chicago Bulls", "骑士": "Cleveland Cavaliers",
    "独行侠": "Dallas Mavericks", "掘金": "Denver Nuggets", "活塞": "Detroit Pistons",
    "勇士": "Golden State Warriors", "火箭": "Houston Rockets", "步行者": "Indiana Pacers",
    "快船": "Los Angeles Clippers", "湖人": "Los Angeles Lakers", "灰熊": "Memphis Grizzlies",
    "热火": "Miami Heat", "雄鹿": "Milwaukee Bucks", "森林狼": "Minnesota Timberwolves",
    "鹈鹕": "New Orleans Pelicans", "尼克斯": "New York Knicks", "雷霆": "Oklahoma City Thunder",
    "魔术": "Orlando Magic", "76人": "Philadelphia 76ers", "太阳": "Phoenix Suns",
    "开拓者": "Portland Trail Blazers", "国王": "Sacramento Kings", "马刺": "San Antonio Spurs",
    "猛龙": "Toronto Raptors", "爵士": "Utah Jazz", "奇才": "Washington Wizards",
}

THRESHOLD_CHEAP = 1.05   # 竞彩便宜
THRESHOLD_EXPENSIVE = 0.95  # 竞彩明显贵


def _load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def _dec_american(ml):
    """美式赔率 → 欧赔"""
    try:
        a = float(str(ml).replace("+", ""))
        return (1 + a / 100) if a > 0 else (1 + 100 / abs(a))
    except Exception:
        return None


def _fair_two_way(o1, o2):
    try:
        i1, i2 = 1.0 / o1, 1.0 / o2
        return i1 / (i1 + i2), i2 / (i1 + i2)
    except Exception:
        return None, None


def _dk_probs(date_et_str):
    """当日 DK 去水概率 {(away_en, home_en): (p_away, p_home)} + spread/total"""
    out = {}
    hist = _load(DK_FILE, [])
    for h in hist:
        if h.get("game_date") != date_et_str:
            continue
        key = (str(h.get("away", "")).strip(), str(h.get("home", "")).strip())
        mlh, mla = h.get("ml_home"), h.get("ml_away")
        try:
            ah, aa = _dec_american(mlh), _dec_american(mla)
            pa, ph = _fair_two_way(aa, ah)
            if pa is not None:
                out[key] = {"p_away": pa, "p_home": ph,
                            "spread": h.get("spread"), "total": h.get("total")}
        except Exception:
            pass
    return out


def _poly_probs(date_et_str, teams_of_day):
    """预测市场概率 {(away_en, home_en): (p_away, p_home)}，网络失败返回 {}"""
    out = {}
    try:
        from nba_volume_bridge import fetch_volume_data, volume_features_for_game
        vol = fetch_volume_data()
        for away_en, home_en in teams_of_day:
            vf = volume_features_for_game(away_en, home_en, date_et_str, vol)
            if vf and vf.get("poly_home_prob") is not None:
                ph = vf["poly_home_prob"]
                out[(away_en, home_en)] = {"p_home": ph, "p_away": 1.0 - ph}
    except Exception:
        pass
    return out


def _aliyun_crosscheck(date_et_str, jc_games):
    """阿里云实时竞彩价 vs 500网快照竞彩价 → 双源交叉校验。

    返回 {(away_en, home_en): {"jc_odds_home":, "jc_odds_away":,
                              "aliyun_odds_home":, "aliyun_odds_away":,
                              "diff_home":, "diff_away":, "fresh": bool}}
    价差 >2% = 500网有缓存延迟，阿里云实时价更准。
    """
    try:
        from nba_aliyun_data import fetch_aliyun_odds
        ao = fetch_aliyun_odds(date_et_str)
        if not isinstance(ao, list):
            return {}
    except Exception:
        return {}
    out = {}
    for g in ao:
        if not isinstance(g, dict):
            continue
        away_en = CN2EN.get(g.get("away_cn", ""), "")
        home_en = CN2EN.get(g.get("home_cn", ""), "")
        if not away_en or not home_en:
            continue
        key = (away_en, home_en)
        out[key] = {
            "jc_odds_home": None, "jc_odds_away": None,
            "aliyun_odds_home": g.get("odds_home"),
            "aliyun_odds_away": g.get("odds_away"),
            "diff_home": None, "diff_away": None,
            "fresh": True,
        }
    # 匹配 500 网快照赔率
    for g in jc_games:
        away_en = CN2EN.get(g.get("away_cn", ""), "")
        home_en = CN2EN.get(g.get("home_cn", ""), "")
        key = (away_en, home_en)
        if key in out:
            out[key]["jc_odds_home"] = g.get("odds_home")
            out[key]["jc_odds_away"] = g.get("odds_away")
            try:
                if out[key]["jc_odds_home"] and out[key]["aliyun_odds_home"]:
                    out[key]["diff_home"] = round(
                        abs(float(out[key]["jc_odds_home"]) - float(out[key]["aliyun_odds_home"]))
                        / float(out[key]["jc_odds_home"]) * 100, 1)
                if out[key]["jc_odds_away"] and out[key]["aliyun_odds_away"]:
                    out[key]["diff_away"] = round(
                        abs(float(out[key]["jc_odds_away"]) - float(out[key]["aliyun_odds_away"]))
                        / float(out[key]["jc_odds_away"]) * 100, 1)
            except Exception:
                pass
    return out


def _model_totals(date_et_str):
    """从台账读当日模型总分预测 {(away_en, home_en): total}。"""
    try:
        led = json.load(open(os.path.join(BASE, "nba_predictions_log.json"), encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    for r in led:
        if r.get("game_date") != date_et_str:
            continue
        if r.get("total") is None:
            continue
        out[(r.get("away", ""), r.get("home", ""))] = float(r["total"])
    return out


def compare_odds(date_et_str):
    """生成逐场三源比对表 → 写 nba_odds_compare.json 并返回。

    date_et_str: 美东比赛日 YYYY-MM-DD（竞彩挂盘为北京日=美东+1，自动尝试两个日期）。
    """
    jc_snap = _load(JC_FILE, [])
    if isinstance(jc_snap, dict):
        jc_snap = [jc_snap]
    bj_date = (datetime.strptime(date_et_str, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    jc_games = []
    for snap in jc_snap:
        for g in (snap.get("games") or []):
            if g.get("date") in (bj_date, date_et_str):
                jc_games.append(g)
    if not jc_games:
        return {"date": date_et_str, "games": [], "note": "无竞彩挂盘数据"}

    dk = _dk_probs(date_et_str)
    model_totals = _model_totals(date_et_str)
    teams_of_day = [(CN2EN.get(g.get("away_cn", ""), ""), CN2EN.get(g.get("home_cn", ""), "")) for g in jc_games]
    poly = _poly_probs(date_et_str, [t for t in teams_of_day if t[0] and t[1]])
    aliyun_xc = _aliyun_crosscheck(date_et_str, jc_games)

    result = []
    for g in jc_games:
        away_en = CN2EN.get(g.get("away_cn", ""), "")
        home_en = CN2EN.get(g.get("home_cn", ""), "")
        key = (away_en, home_en)
        dkd = dk.get(key)
        pld = poly.get(key)

        # 外部市场共识（DK + poly 平均；单源时用单源；都无时 None）
        if dkd and pld:
            mkt_p_home = (dkd["p_home"] + pld["p_home"]) / 2
            mkt_p_away = 1 - mkt_p_home
            sources = 2
        elif dkd:
            mkt_p_home = dkd["p_home"]
            mkt_p_away = 1 - mkt_p_home
            sources = 1
        elif pld:
            mkt_p_home = pld["p_home"]
            mkt_p_away = 1 - mkt_p_home
            sources = 1
        else:
            mkt_p_home = mkt_p_away = None
            sources = 0

        row = {
            "num": g.get("num", ""),
            "time": g.get("time", ""),
            "away_cn": g.get("away_cn", ""), "home_cn": g.get("home_cn", ""),
            "away_en": away_en, "home_en": home_en,
            "jc": {
                "odds_home": g.get("odds_home"), "odds_away": g.get("odds_away"),
                "rfsf_home": g.get("rfsf_home"), "rfsf_away": g.get("rfsf_away"),
                "dxf_over": g.get("dxf_over"), "dxf_under": g.get("dxf_under"),
                "rangfen": g.get("rangfen"), "yszf": g.get("yszf"),
            },
            "dk": {"spread": dkd.get("spread") if dkd else None,
                   "total": dkd.get("total") if dkd else None},
            "aliyun": aliyun_xc.get(key, {}),
            "mkt_p_home": round(mkt_p_home, 4) if mkt_p_home is not None else None,
            "mkt_p_away": round(mkt_p_away, 4) if mkt_p_away is not None else None,
            "mkt_sources": sources,
        }

        # 独赔 edge（竞彩贵贱判定）
        edges = {}
        for side, jc_o, p_mkt in (("home", g.get("odds_home"), mkt_p_home),
                                  ("away", g.get("odds_away"), mkt_p_away)):
            try:
                if jc_o and p_mkt:
                    edges[side] = round(float(jc_o) * p_mkt, 4)
            except Exception:
                pass
        row["edges"] = edges

        # 判定：取两边 edge 中最优方向
        if edges:
            best_side = max(edges, key=edges.get)
            best_edge = edges[best_side]
            if best_edge >= THRESHOLD_CHEAP:
                verdict, tag = "cheap", "竞彩便宜"
            elif best_edge <= THRESHOLD_EXPENSIVE:
                verdict, tag = "expensive", "竞彩贵"
            else:
                verdict, tag = "neutral", "平价"
            row["verdict"] = verdict
            row["verdict_tag"] = tag
            row["best_side"] = best_side
            row["best_edge"] = best_edge
        else:
            row["verdict"] = "unknown"
            row["verdict_tag"] = "无外部市场对照"

        # 让分线/总分线差异（口径展示，不判定方向）
        # 竞彩 rangfen 与 ESPN spread 同为"主队视角"（负=主队让分），直减得线差
        try:
            if row["dk"].get("spread") is not None and g.get("rangfen") is not None:
                row["spread_diff"] = round(float(g["rangfen"]) - float(row["dk"]["spread"]), 2)
            if row["dk"].get("total") is not None and g.get("yszf") is not None:
                row["total_diff"] = round(float(g["yszf"]) - float(row["dk"]["total"]), 2)
        except Exception:
            pass

        # ── 大小分方向推荐（2026-12-08 用户要求）──
        # 模型总分 vs 市场总分线：模型明显高于线→大分；明显低于→小分；±4 分内→胶着无倾向
        model_total = model_totals.get((away_en, home_en))
        mkt_total = row["dk"].get("total") if row["dk"].get("total") is not None else g.get("yszf")
        row["model_total"] = model_total
        row["mkt_total"] = mkt_total
        if model_total is not None and mkt_total is not None:
            delta = model_total - float(mkt_total)
            row["ou_delta"] = round(delta, 1)
            if delta >= 4.0:
                row["ou_verdict"], row["ou_tag"] = "over", "大分"
            elif delta <= -4.0:
                row["ou_verdict"], row["ou_tag"] = "under", "小分"
            else:
                row["ou_verdict"], row["ou_tag"] = "tossup", "胶着"
        else:
            row["ou_verdict"], row["ou_tag"] = "no_model", "无模型对照"

        result.append(row)

    payload = {"date": date_et_str, "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
               "games": result}
    tmp = OUT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
        f.flush()
    os.replace(tmp, OUT_FILE)
    return payload


if __name__ == "__main__":
    import sys
    d = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y-%m-%d")
    p = compare_odds(d)
    print(f"[compare] {len(p['games'])} 场比对完成 → {OUT_FILE}")
    for g in p["games"]:
        print(f"  {g['away_cn']} @ {g['home_cn']}: {g.get('verdict_tag')} "
              f"edges={g.get('edges')} mkt_p={g.get('mkt_p_home')}/{g.get('mkt_p_away')}")
