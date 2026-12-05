# -*- coding: utf-8 -*-
"""nba_player_stats — 球员逐场数据（近 N 场 form）。

数据源：balldontlie v1 box_scores（免费 API key）。
  GET /v1/games/{id}/box_scores → 每场球员得分/篮板/助攻/分钟

用途：
  1. 球员级 form（近5/10场得分趋势）——团队评分一样的场，球星状态不同
  2. 交易影响计算——新加入球员的近期表现
  3. 伤病恢复判断——复出球员的状态恢复程度
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
PSTAT_FILE = os.path.join(BASE, "nba_player_stats.json")
CACHE_DAYS = 3

BDL_KEY = os.environ.get("BDL_API_KEY", "")
BDL_URL = "https://api.balldontlie.io/v1"


def _get(path, params=None):
    url = f"{BDL_URL}{path}"
    if params:
        from urllib.parse import urlencode
        url += "?" + urlencode(params)
    req = urllib.request.Request(url, headers={
        "Authorization": BDL_KEY, "User-Agent": "Mozilla/5.0"
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def fetch_player_game_stats(date_str, home_en, away_en):
    """拉取单场球员统计 → {player: {pts, reb, ast, min}}。

    balldontlie 用 game_id，先查 games 端点拿 id。
    """
    # 查 game id
    params = {"start_date": date_str, "end_date": date_str}
    games = _get("/games", params)
    game_id = None
    for g in games.get("data", []):
        ht = g.get("home_team", {}).get("abbreviation", "")
        at = g.get("visitor_team", {}).get("abbreviation", "")
        # 简化匹配：用队名缩写
        if home_en and away_en:
            # balldontlie 用缩写如 DAL/MIA
            abbr_map = {
                "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN",
                "Charlotte Hornets": "CHA", "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE",
                "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN", "Detroit Pistons": "DET",
                "Golden State Warriors": "GSW", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
                "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL", "Memphis Grizzlies": "MEM",
                "Miami Heat": "MIA", "Milwaukee Bucks": "MIL", "Minnesota Timberwolves": "MIN",
                "New Orleans Pelicans": "NOP", "New York Knicks": "NYK", "Oklahoma City Thunder": "OKC",
                "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI", "Phoenix Suns": "PHX",
                "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC", "San Antonio Spurs": "SAS",
                "Toronto Raptors": "TOR", "Utah Jazz": "UTA", "Washington Wizards": "WAS",
            }
            h_abbr = abbr_map.get(home_en, "")
            a_abbr = abbr_map.get(away_en, "")
            if h_abbr and a_abbr and ht == h_abbr and at == a_abbr:
                game_id = g.get("id")
                break
    if not game_id:
        return {}

    # 拉 box score
    bs = _get(f"/games/{game_id}/box_scores")
    out = {}
    for side in ("home", "visitor"):
        for p in bs.get(side, {}).get("players", []):
            name = p.get("player", {}).get("name", "")
            stats = p.get("stats", {})
            out[name] = {
                "pts": stats.get("pts", 0),
                "reb": stats.get("reb", 0),
                "ast": stats.get("ast", 0),
                "min": stats.get("min", 0),
            }
    return out


def save_player_stats(stats_data):
    with open(PSTAT_FILE, "w", encoding="utf-8") as f:
        json.dump({"asof": datetime.now().strftime("%Y-%m-%d"), "stats": stats_data},
                  f, ensure_ascii=False)


def load_player_stats():
    if not os.path.exists(PSTAT_FILE):
        return {}
    try:
        d = json.load(open(PSTAT_FILE, encoding="utf-8"))
        asof = datetime.strptime(d.get("asof", "2000-01-01"), "%Y-%m-%d")
        if (datetime.now() - asof).days > CACHE_DAYS:
            return {}
        return d.get("stats", {})
    except Exception:
        return {}


def player_recent_form(player_name, n_games=5):
    """球员近 N 场得分趋势。

    返回 {avg_pts, trend, last_5} 或 None。
    """
    stats = load_player_stats()
    # 按日期排序，取最近 N 场
    game_dates = sorted(stats.keys(), reverse=True)[:n_games]
    pts_list = []
    for d in game_dates:
        for pname, ps in stats[d].items():
            if player_name.lower() in pname.lower() or pname.lower() in player_name.lower():
                pts_list.append(ps["pts"])
                break
    if not pts_list:
        return None
    avg = sum(pts_list) / len(pts_list)
    # 趋势：最近一场 vs 均值
    trend = "up" if pts_list[0] > avg * 1.15 else ("down" if pts_list[0] < avg * 0.85 else "flat")
    return {"avg_pts": round(avg, 1), "trend": trend, "last_5": pts_list}


if __name__ == "__main__":
    # 测试：拉一场比赛
    stats = fetch_player_game_stats("2026-12-04", "Dallas Mavericks", "San Antonio Spurs")
    if stats:
        print(f"球员统计 {len(stats)} 人")
        for name, ps in list(stats.items())[:5]:
            print(f"  {name}: {ps['pts']}分 {ps['reb']}板 {ps['ast']}助 {ps['min']}分钟")
    else:
        print("无数据（balldontlie 可能 403 或无该场数据）")
