# -*- coding: utf-8 -*-
"""分池台账 v0.3（适配当前系统）—— 胜负与让分分开判 + 甜点区/逆行区/盘口比对/让分delta区。

移植自终版 nba_pool_ledger.py，适配当前数据源：
  - 竞彩赔率：nba_jc_odds.json（500网）替代 nba_jc_official_hist.json
  - DK盘口：nba_odds_history.json（已有）
  - 甜点/逆行标记：从预测台账+竞彩赔率+DK赔率自动计算（替代 nba_day_result_*.json）

四条规则：
  1. 胜负：甜点区优先（方向 75.6%），非甜点按常规（66.1%），排除 diff>10pp（51.2%）
  2. 让分：delta∈[+1.5,+4.5] 观察池，ATS 69%
  3. 逆行区：只记账不下注（方向 50%，n=22）
  4. 反向：不纳入规则（数据不支持）
"""
from __future__ import annotations

import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(BASE, "nba_pool_ledger.json")
PRED = os.path.join(BASE, "nba_predictions_log.json")
JC = os.path.join(BASE, "nba_jc_odds.json")
DK = os.path.join(BASE, "nba_odds_history.json")
BJ = timezone(timedelta(hours=8))

TEAM_MAP = {
    "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN",
    "Charlotte Hornets": "CHA", "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE",
    "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN", "Detroit Pistons": "DET",
    "Golden State Warriors": "GS", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
    "LA Clippers": "LAC", "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL",
    "Memphis Grizzlies": "MEM", "Miami Heat": "MIA", "Milwaukee Bucks": "MIL",
    "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NO", "New York Knicks": "NY",
    "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI",
    "Phoenix Suns": "PHX", "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC",
    "San Antonio Spurs": "SA", "Toronto Raptors": "TOR", "Utah Jazz": "UTAH",
    "Washington Wizards": "WSH",
}
ALIAS = {"NYK": "NY", "GSW": "GS", "UTA": "UTAH", "NOP": "NO", "SAS": "SA", "WAS": "WSH"}

DIR_MAX_DIFF = 0.10
RULES = {
    "胜负": "甜点区优先；非甜点按常规；排除 diff>10pp",
    "让分": "delta∈[+1.5,+4.5] 观察中（正确口径 69.0%，CI 51–83）",
    "逆行区": "只记账不下注，攒 20 腿后验方向是否 50%",
    "反向": "不纳入任何规则（数据不支持）",
}
SPREAD_LO, SPREAD_HI = 1.5, 4.5


def ab(x):
    x = (x or "").strip()
    if x in TEAM_MAP:
        return TEAM_MAP[x]
    x = x.upper()
    return ALIAS.get(x, x)


def load():
    if os.path.exists(LEDGER):
        return json.load(open(LEDGER, encoding="utf-8"))
    return {"version": "v0.3-pool", "legs": []}


def save(d):
    json.dump(d, open(LEDGER, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def fair_two_way(o1, o2):
    i1, i2 = 1.0 / o1, 1.0 / o2
    return i1 / (i1 + i2)


def _dec(ml):
    a = float(str(ml).replace("+", ""))
    return (1 + a / 100) if a > 0 else (1 + 100 / abs(a))


def norm2(n):
    n = str(n or "").strip()
    return {"Los Angeles Clippers": "LA Clippers"}.get(n, n)


def jc_snapshot(date, away_en, home_en):
    """从 nba_jc_odds.json（500网）取竞彩让分线+独赢赔率。"""
    if not os.path.exists(JC):
        return None
    jc = json.load(open(JC, encoding="utf-8"))
    # nba_jc_odds.json 是 list[ts_entry]，每个含 games
    for entry in jc:
        for g in entry.get("games", []):
            gdate = g.get("date", "")
            if gdate != date:
                continue
            # 队名匹配（500网用中文简称）
            g_home_cn = g.get("home_cn", "")
            g_away_cn = g.get("away_cn", "")
            # 从预测台账取英文队名，映射到中文
            try:
                from nba_predict import TEAM_CN
                home_cn = TEAM_CN.get(home_en, home_en)
                away_cn = TEAM_CN.get(away_en, away_en)
            except Exception:
                home_cn, away_cn = home_en, away_en
            if g_home_cn == home_cn and g_away_cn == away_cn:
                return {
                    "match_num": g.get("num", ""),
                    "hdc": {"line": float(g.get("rangfen") or 0),
                            "h": float(g.get("odds_home") or 0),
                            "a": float(g.get("odds_away") or 0)},
                    "mnl": {"h": float(g.get("odds_home") or 0),
                            "a": float(g.get("odds_away") or 0)},
                }
    return None


def dk_snapshot(date, home_en, away_en):
    """从 nba_odds_history.json 取 DK 独赢赔率（美式→欧赔）。"""
    if not os.path.exists(DK):
        return None
    hist = json.load(open(DK, encoding="utf-8"))
    best = None
    for h in hist:
        if h.get("game_date") != date:
            continue
        if norm2(h.get("home")) != norm2(home_en) or norm2(h.get("away")) != norm2(away_en):
            continue
        mlh, mla = h.get("ml_home"), h.get("ml_away")
        try:
            ah = _dec(mlh)
            aa = _dec(mla)
        except Exception:
            continue
        if not ah or not aa:
            continue
        ih, ia = 1 / ah, 1 / aa
        p_h_dk = ih / (ih + ia)
        best = {"fair_h": 1 / p_h_dk, "fair_a": 1 / (1 - p_h_dk),
                "spread": h.get("spread"), "ml_h": ah, "ml_a": aa}
        break
    return best


def _zones_auto(date, home_en, away_en, p_model_home, p_fair_home):
    """自动判定甜点区/逆行区（替代 nba_day_result_*.json）。

    甜点区：模型与市场方向一致 + |diff| ≤ 10pp（方向命中 75.6%）
    逆行区：模型与市场方向相反（diff 的符号与方向相反）→ contra
    """
    p_model = p_model_home / 100.0
    p_fair = p_fair_home
    diff = p_model - p_fair
    # 方向一致：模型和市场都看好主队或都看好客队
    model_fav_home = p_model >= 0.5
    market_fav_home = p_fair >= 0.5
    direction_agree = model_fav_home == market_fav_home
    # 甜点区：方向一致 + diff 不太大（≤10pp）
    sweet = direction_agree and abs(diff) <= DIR_MAX_DIFF
    # 逆行区：方向相反
    contra = not direction_agree
    return sweet, contra


def add(date, rebuild=False):
    preds = [r for r in json.load(open(PRED, encoding="utf-8")) if r.get("game_date") == date]
    if not preds:
        print(f"[add] {date} 没有预测记录")
        return
    d = load()
    if rebuild:
        d["legs"] = [l for l in d["legs"] if l["date"] != date]
    have = {l["leg_id"] for l in d["legs"]}
    n_add = 0
    for r in preds:
        if r.get("actual_margin") is not None:
            continue
        side_home = r["margin"] > 0
        side = "home" if side_home else "away"
        snap = jc_snapshot(date, r["away"], r["home"])
        if not snap or not snap["mnl"] or not snap["hdc"]:
            continue
        dk = dk_snapshot(date, r["home"], r["away"])
        sweet, contra = _zones_auto(date, r["home"], r["away"],
                                    r.get("p_home", 50), 50)  # p_fair 占位，下面算
        # 算 p_fair（竞彩公平概率）
        o_h, o_a = snap["mnl"]["h"], snap["mnl"]["a"]
        pf_home = fair_two_way(o_h, o_a)
        pm_home = r.get("p_home", 50) / 100.0
        p_model = pm_home if side_home else 1 - pm_home
        p_fair = pf_home if side_home else 1 - pf_home
        diff = p_model - p_fair
        # 重新判定甜点/逆行（用真实 p_fair）
        model_fav_home = pm_home >= 0.5
        market_fav_home = pf_home >= 0.5
        direction_agree = model_fav_home == market_fav_home
        sweet = direction_agree and abs(diff) <= DIR_MAX_DIFF
        contra = not direction_agree
        delta = r["margin"] + snap["hdc"]["line"]
        leg_id = f"{date}|{snap['match_num']}|{side}"
        if leg_id in have:
            continue
        d["legs"].append({
            "leg_id": leg_id,
            "added": datetime.now(BJ).strftime("%Y-%m-%d %H:%M:%S"),
            "date": date, "num": snap["match_num"], "side": side,
            "home": r["home"], "away": r["away"], "stars": r.get("stars"),
            "margin": r["margin"], "p_model": round(p_model, 4),
            "p_fair": round(p_fair, 4),
            "diff_pp": round(100 * diff, 1), "delta": round(delta, 2),
            "sweet": sweet, "contra": contra,
            "dir_pool": "bet" if abs(diff) <= DIR_MAX_DIFF else "skip",
            "spread_pool": "bet" if SPREAD_LO <= delta <= SPREAD_HI else "skip",
            "odds_ml": (o_h if side_home else o_a),
            "jc_line": snap["hdc"]["line"],
            "jc_line_odds": (snap["hdc"]["h"] if side_home else snap["hdc"]["a"]),
            "dk_gap": _dk_gap(snap, dk, side_home) if dk else None,
            "status": "pending", "dir_hit": None, "ats_hit": None,
        })
        have.add(leg_id)
        n_add += 1
        tag = "甜点" if sweet else ("逆行" if contra else "常规")
        pool = d["legs"][-1]["dir_pool"]
        print(f"[add] {snap['match_num']} {tag} diff={100*diff:+.1f}pp({pool}) delta={delta:+.1f}({d['legs'][-1]['spread_pool']})")
    save(d)
    print(f"[add] 新增 {n_add} 条，累计 {len(d['legs'])} 条")


def _dk_gap(snap, dk, side_home):
    """跨盘口信息差：竞彩独赢价 vs DK 公平价。"""
    if not dk:
        return None
    fair = dk["fair_h"] if side_home else dk["fair_a"]
    jc = snap["mnl"]["h"] if side_home else snap["mnl"]["a"]
    return (round(fair, 2), round(jc - fair, 2))


def settle():
    d = load()
    idx = {}
    for r in json.load(open(PRED, encoding="utf-8")):
        if r.get("actual_margin") is not None:
            idx[(r["game_date"], r["home"], r["away"])] = r
    n = 0
    for l in d["legs"]:
        if l["status"] == "settled":
            continue
        r = idx.get((l["date"], l["home"], l["away"]))
        if not r:
            continue
        am = r["actual_margin"]
        sh = l["side"] == "home"
        l["actual_margin"] = am
        l["dir_hit"] = (am > 0) == sh
        if l.get("jc_line") is not None:
            cover = (am + l["jc_line"]) if sh else (-am - l["jc_line"])
            l["ats_hit"] = cover > 0
        l["status"] = "settled"
        n += 1
    save(d)
    print(f"[settle] 结算 {n} 条")


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (100 * max(0, c - h), 100 * min(1, c + h))


def report():
    d = load()
    legs = [l for l in d["legs"] if l["status"] == "settled"]
    print("规则：胜负=甜点优先+排除diff>10pp｜让分=delta∈[1.5,4.5]｜逆行=只记账｜反向=不用")
    if not legs:
        print("[report] 已结算 0 条")
        return
    print(f"=== 分池台账 v0.3（已结算 {len(legs)}）===")
    for name, key, hitkey, odkey in (("方向", "dir_pool", "dir_hit", "odds_ml"),
                                     ("让分", "spread_pool", "ats_hit", "jc_line_odds")):
        print(f"-- {name}")
        for p in ("bet", "skip"):
            b = [l for l in legs if l[key] == p and l.get(hitkey) is not None]
            if not b:
                continue
            h = sum(1 for l in b if l[hitkey])
            ev = sum((l[odkey] if l[hitkey] else 0) for l in b) / len(b) - 1
            lo, hi = wilson(h, len(b))
            print(f"   {p:4s} n={len(b):2d} 命中 {100*h/len(b):5.1f}% [{lo:.0f}–{hi:.0f}] EV {100*ev:+6.1f}%")
    # 甜点区/逆行区分桶
    for zone, flag in (("甜点区", "sweet"), ("逆行区", "contra")):
        b = [l for l in legs if l.get(flag) and l.get("dir_hit") is not None]
        if b:
            h = sum(1 for l in b if l["dir_hit"])
            lo, hi = wilson(h, len(b))
            print(f"   {zone:6s} n={len(b):2d} 方向命中 {100*h/len(b):5.1f}% [{lo:.0f}–{hi:.0f}]")
    # 盘口比对统计
    gaps = [l["dk_gap"] for l in legs if l.get("dk_gap")]
    if gaps:
        pos = sum(1 for g in gaps if g[1] > 0.02)   # 竞彩贵
        neg = sum(1 for g in gaps if g[1] < -0.02)   # 竞彩便宜
        print(f"   盘口比对 n={len(gaps)} 竞彩贵{pos} 竞彩便宜{neg}")


def brief_lines(date=None, max_n=8):
    """执行清单：甜点区=重点 / 让分delta观察池 / 常规 / 逆行区只记账。"""
    d = load()
    legs = d.get("legs") or []
    if not legs:
        return ["【今日】台账空"]
    if date is None:
        date = max(l["date"] for l in legs)
    day = [l for l in legs if l["date"] == date and l.get("status") == "pending"]
    sweet = [l for l in day if l.get("sweet") and not l.get("contra") and l.get("dir_pool") == "bet"]
    spr = sorted([l for l in day if not l.get("contra") and l.get("spread_pool") == "bet"
                  and not l.get("sweet")], key=lambda l: -abs(l.get("delta") or 0))
    spr_ids = {l["leg_id"] for l in spr} | {l["leg_id"] for l in sweet}
    dirs = sorted([l for l in day if not l.get("contra") and l.get("dir_pool") == "bet"
                  and l["leg_id"] not in spr_ids], key=lambda l: -abs(l.get("diff_pp") or 0))
    rec = [l for l in day if l.get("contra") and not (l.get("dir_pool") == "bet" or l.get("spread_pool") == "bet")]
    out = []
    if sweet:
        out.append(f"【重点·甜点区】{len(sweet)} 腿（方向命中 75.6%，跨盘口信息差已标）")
        for i, l in enumerate(sweet[:max_n], 1):
            gap = l.get("dk_gap")
            gap_s = ""
            if gap:
                if gap[1] > 0.02:
                    gap_s = f"｜竞彩高 {abs(gap[1]):.2f}⇒性价比恶化·配额减"
                elif gap[1] < -0.02:
                    gap_s = f"｜竞彩低 {abs(gap[1]):.2f}⇒红利"
                else:
                    gap_s = "｜价差≈0"
            name = l["home"] if l["side"] == "home" else l["away"]
            out.append(f"{i}) {l['num']} {name} 胜 @{l.get('odds_ml', 0):.2f}｜DK公平 {gap[0] if gap else '—'}{gap_s}")
    rest = spr + dirs
    out.append(f"【常规】{len(rest)} 腿" if rest else "【常规】0 腿")
    for i, l in enumerate(rest[:max_n], 1):
        name = l["home"] if l["side"] == "home" else l["away"]
        if l.get("spread_pool") == "bet":
            ln = (l["jc_line"] if l["side"] == "home" else -l["jc_line"]) if l.get("jc_line") is not None else 0
            out.append(f"{i}) {l['num']} {name} {ln:+.1f} @{l.get('jc_line_odds', 0):.2f}｜让分观察·Δ{abs(l.get('delta', 0)):.1f}")
        else:
            out.append(f"{i}) {l['num']} {name} 胜 @{l.get('odds_ml', 0):.2f}｜胜负 diff{l.get('diff_pp', 0):+.1f}pp")
    if rec:
        nm = [f"{l['num']}{l['home'] if l['side']=='home' else l['away']}" for l in rec[:3]]
        out.append("记账不下注（逆行区）: " + "、".join(nm))
    if not sweet and not rest and not rec:
        return ["【今日】0 腿（四条规则下无达标腿）"]
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("add"); a.add_argument("--date", required=True); a.add_argument("--rebuild", action="store_true")
    sub.add_parser("settle"); sub.add_parser("report"); sub.add_parser("brief")
    args = ap.parse_args()
    if args.cmd == "add":
        add(args.date, args.rebuild)
    elif args.cmd == "settle":
        settle()
    elif args.cmd == "report":
        report()
    elif args.cmd == "brief":
        for ln in brief_lines():
            print(ln)
