# -*- coding: utf-8 -*-
"""nba_player_minutes — 球员真实分钟数采集（ESPN box score）。

用途：伤病影响折算 impact=(EPM+2)×MPG/48 中的 MPG 原为 EPM 站"预计分钟"，
     本模块用 ESPN 赛后 box score 的真实分钟（近 5 场均值）覆盖，
     让折算从"估"变"算"（缺阵分钟少的老将不再按满勤高估影响）。

数据源：ESPN scoreboard（拿 event id）+ summary（box score 含球员 MIN）
     —— 本机 403，云端 US runner 可用（与现有 scoreboard 抓取同链路）。
缓存：nba_player_minutes.json {球员名: {team, avg_mpg, last, n, src:"actual"}}
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "nba_player_minutes.json")
MAX_DATES = 12          # 回看天数（覆盖近 5+ 场）
MAX_GAMES = 120         # 单次采集上限（防 API 过载）
SUMMARY_TMPL = ("https://site.api.espn.com/apis/site/v2/sports/basketball/"
                "nba/summary?event={eid}")


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _scoreboard_events(date_str):
    """某美东日期的 ESPN 赛程 → [(event_id, away, home)]"""
    url = (f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"
           f"scoreboard?dates={date_str.replace('-', '')}")
    try:
        d = _get(url)
    except Exception:
        return []
    out = []
    for ev in d.get("events", []):
        comps = ev.get("competitions") or [{}]
        if not comps:
            continue
        c = comps[0]
        away = (c.get("competitors") or [{}])[0].get("team", {}).get("displayName", "")
        home = (c.get("competitors") or [{}, {}])[1].get("team", {}).get("displayName", "") \
            if len(c.get("competitors") or []) > 1 else ""
        if away and home:
            out.append((ev.get("id"), away, home))
    return out


def _box_minutes(eid):
    """单场 summary → [(球员名, 分钟)]"""
    try:
        d = _get(SUMMARY_TMPL.format(eid=eid))
    except Exception:
        return []
    out = []
    for side in ("away", "home"):
        for p in ((d.get("boxscore") or {}).get(side) or []):
            name = (p.get("athlete") or {}).get("displayName", "")
            try:
                mins = float(p.get("minutes") or 0)
            except (TypeError, ValueError):
                mins = 0.0
            if name:
                out.append((name, mins))
    return out


def collect(dates=None, quiet=False):
    """采集 dates（美东日期列表）内完赛的真实分钟 → 写缓存并返回。"""
    if dates is None:
        today = datetime.now()
        dates = [(today - timedelta(days=k)).strftime("%Y-%m-%d")
                 for k in range(MAX_DATES, 0, -1)]

    cache = {}
    try:
        cache = json.load(open(OUT, encoding="utf-8"))
        if not isinstance(cache, dict):
            cache = {}
    except Exception:
        cache = {}

    n_games = 0
    for d in dates:
        for eid, away, home in _scoreboard_events(d):
            if n_games >= MAX_GAMES:
                break
            for name, mins in _box_minutes(eid):
                rec = cache.setdefault(name, {"team": "", "games": []})
                rec["games"].append({"date": d, "min": round(mins, 1)})
                # 队名取该球员出现最多的队（简易）
                rec["team"] = home if name in home else away
            n_games += 1
        if n_games >= MAX_GAMES:
            break

    # 汇总：近 5 场均值 MPG
    out = {}
    for name, rec in cache.items():
        gs = sorted(rec.get("games", []), key=lambda x: x["date"])[-5:]
        if not gs:
            continue
        avg = sum(g["min"] for g in gs) / len(gs)
        out[name] = {
            "team": rec.get("team", ""),
            "avg_min": round(avg, 1),
            "mpg": round(avg / 48.0, 2),
            "last_min": gs[-1]["min"],
            "n_games": len(gs),
            "src": "actual",
        }
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    if not quiet:
        print(f"[minutes] 采集 {n_games} 场，球员 {len(out)} 人 → {os.path.basename(OUT)}")
    return out


def actual_mpg(player_name):
    """球员近 5 场真实场均分钟（48 分钟制）；无数据返回 None。"""
    try:
        d = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        return None
    rec = d.get(player_name)
    if not rec:
        return None
    return rec.get("mpg")


if __name__ == "__main__":
    import sys
    d = sys.argv[1] if len(sys.argv) > 1 else None
    collect(dates=[d] if d else None)
    top = sorted(collect.__globals__ and json.load(open(OUT, encoding="utf-8")).items(),
                 key=lambda kv: -(kv[1].get("mpg") or 0))[:5]
    for name, rec in top:
        print(f"  {name:<28} {rec['team'][:14]:<16} MPG {rec['mpg']:.2f}"
              f"（{rec['n_games']} 场均值 {rec['avg_min']:.1f} 分钟）")
