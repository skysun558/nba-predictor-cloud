# -*- coding: utf-8 -*-
"""nba_final_roster — 赛前最终名单快照（临场窗口）。

用途：捕捉"竞彩挂盘后→开赛前"的突发伤停变化——这是竞彩错价最可能出现的窗口。
     每日 21:30（北京）运行一次：拉 ESPN 官方伤病端点，
     与基线 nba_injury_state.json 对比 → 输出每场最终名单 + 状态变化 → nba_final_roster.json，
     供简报"临场最终名单"板块展示，并标记"临场突变"的场次（配合 DK 线移看市场是否已定价）。

数据源：ESPN injuries 端点（Rotowire 数据，与 nba_injury_alert 同源）。
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
INJ_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
STATE_FILE = os.path.join(BASE, "nba_injury_state.json")
OUT_FILE = os.path.join(BASE, "nba_final_roster.json")


def _get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def fetch_injuries():
    """ESPN 伤病端点 → {队名: {球员: 状态}}"""
    try:
        d = _get(INJ_URL)
    except Exception as e:
        print(f"[final_roster] ESPN 伤病端点失败: {e}")
        return {}
    out = {}
    for t in d.get("injuries", []):
        team = t.get("team", {}).get("name", "") or t.get("team", {}).get("abbreviation", "")
        if not team:
            continue
        m = {}
        for inj in t.get("injuries", []) or []:
            name = inj.get("name", "").replace(" ", "").lower()
            if not name:
                continue
            status = inj.get("status", "") or inj.get("type", "")
            if isinstance(status, dict):
                status = status.get("value", "")
            m[name] = str(status)
        if m:
            out[team] = m
    return out


def _norm(s):
    return str(s or "").replace(" ", "").lower()


def diff_vs_baseline(current):
    """与基线对比 → {team: {player: {from, to}}} 变化 + 当前全量状态"""
    try:
        base = json.load(open(STATE_FILE, encoding="utf-8"))
    except Exception:
        base = {}
    changed = {}
    for team, players in current.items():
        bp = base.get(team, {}) if isinstance(base.get(team), dict) else {}
        chg = {}
        for pname, status in players.items():
            old = bp.get(pname)
            if old != status:
                chg[pname] = {"from": old or "新增", "to": status or "解除"}
        if chg:
            changed[_norm(team)] = chg
    return changed


def collect(date_et_str):
    """采集当日最终名单 → 写 nba_final_roster.json 并返回。"""
    current = fetch_injuries()
    if not current:
        return {"date": date_et_str, "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "games": [], "note": "ESPN 伤病端点无数据"}
    changed = diff_vs_baseline(current)
    games = []
    for team, chg in changed.items():
        games.append({"team": team, "changed": chg,
                      "n_changed": len(chg)})
    payload = {"date": date_et_str,
               "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
               "n_teams_changed": len(games),
               "games": games}
    tmp = OUT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
        f.flush()
    os.replace(tmp, OUT_FILE)
    total_chg = sum(g["n_changed"] for g in games)
    print(f"[final_roster] {len(games)} 队有临场变化，共 {total_chg} 人 → {os.path.basename(OUT_FILE)}")
    return payload


if __name__ == "__main__":
    import sys
    d = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y-%m-%d")
    p = collect(d)
    for g in p.get("games", [])[:10]:
        print(f"  {g['team']}: {g['n_changed']} 人变化")
        for pn, c in list(g["changed"].items())[:4]:
            print(f"    {pn}: {c['from']} → {c['to']}")
