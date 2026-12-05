# -*- coding: utf-8 -*-
"""nba_espn_data — ESPN 公开数据层（免密钥）。

两个端点：
1. 交易流水：site.api.espn.com/.../transactions?season=2026&limit=500
   - season 用赛季起始年（2026 = 2026-27）
   - 同一笔交易在买卖双方各出现一条，需按 (date, description) 去重
   - 仅有文字 description，无结构化 from/to 字段

2. 球员逐场 game log：site.web.api.espn.com/.../athletes/{id}/gamelog?season=2027
   - season 用结束年（与交易端点相反）
   - 球员 ID 从搜索端点 uid 提取
   - 数值在 seasonTypes[].categories[].events[].stats[]，需与顶层 names[] 按序拼接

本地缓存：nba_espn_cache.json，过期自动拉取。
云端 US 节点可达（本机 403 时降级缓存）。
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(BASE, "nba_espn_cache.json")
CACHE_DAYS = 3

ESPN_TX = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/transactions?season={season}&limit=500"
ESPN_GAMELOG = "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/{aid}/gamelog?season={season}"
ESPN_SEARCH = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/athletes?search={name}"


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _load_cache():
    if not os.path.exists(CACHE_FILE):
        return {}
    try:
        d = json.load(open(CACHE_FILE, encoding="utf-8"))
        asof = datetime.strptime(d.get("asof", "2000-01-01"), "%Y-%m-%d")
        if (datetime.now() - asof).days > CACHE_DAYS:
            return {}
        return d.get("data", {})
    except Exception:
        return {}


def _save_cache(data):
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump({"asof": datetime.now().strftime("%Y-%m-%d"), "data": data},
                  f, ensure_ascii=False)


def fetch_transactions(season=2026):
    """拉取交易流水，返回 [{date, team, type, players_in, players_out, desc}]。

    ESPN transactions 格式：items[].transactions[]，同一交易在买卖双方各出现一条。
    去重：按 (date, description) 去重。
    """
    url = ESPN_TX.format(season=season)
    try:
        data = _get(url)
    except Exception:
        return _load_cache().get("transactions", [])

    items = data.get("items", [])
    seen = set()
    out = []
    for item in items:
        d = item.get("date", "")[:10]
        desc = item.get("description", "")
        key = (d, desc)
        if key in seen:
            continue
        seen.add(key)
        # 解析 transactions 子结构
        tx_type = item.get("type", "")
        team = item.get("team", {}).get("displayName", "")
        players_in = []
        players_out = []
        for t in item.get("transactions", []):
            ttype = t.get("type", "")
            direction = t.get("direction", "")
            for p in t.get("players", []):
                name = p.get("shortName") or (p.get("firstName", "") + " " + p.get("lastName", "")).strip()
                if direction == "in" or "acquired" in t.get("description", "").lower():
                    players_in.append(name)
                else:
                    players_out.append(name)
        out.append({
            "date": d, "team": team, "type": tx_type,
            "players_in": players_in, "players_out": players_out,
            "desc": desc[:200],
        })

    # 缓存
    cache = _load_cache()
    cache["transactions"] = out
    _save_cache(cache)
    return out


def fetch_player_gamelog(athlete_id, season=2027):
    """拉取球员逐场 game log，返回 [{date, team, pts, reb, ast, min}]。

    ESPN game log 格式：athletes[0].gamelog.games[]
    stats 在 seasonTypes[].categories[].events[].stats[]，
    需与顶层 names[] 按序拼接。
    """
    url = ESPN_GAMELOG.format(aid=athlete_id, season=season)
    try:
        data = _get(url)
    except Exception:
        return []

    athletes = data.get("athletes", [])
    if not athletes:
        return []
    games = athletes[0].get("gamelog", {}).get("games", [])
    out = []
    for g in games:
        names = g.get("names", [])
        stats = g.get("stats", {})
        # 按序拼接 names + stats
        pts = reb = ast = minutes = 0
        for i, name in enumerate(names):
            val = stats.get(str(i), stats.get(name, {}))
            if isinstance(val, dict):
                pts += val.get("pts", 0) or 0
                reb += val.get("reb", 0) or 0
                ast += val.get("ast", 0) or 0
                minutes += val.get("min", 0) or 0
            elif isinstance(val, (int, float)):
                pass  # 单个值无法区分 pts/reb/ast
        out.append({
            "date": g.get("date", "")[:10],
            "team": g.get("team", {}).get("displayName", ""),
            "pts": pts, "reb": reb, "ast": ast, "min": minutes,
        })
    return out


def search_athlete(name):
    """搜索球员 ID，返回 athlete_id。"""
    url = ESPN_SEARCH.format(name=name.replace(" ", "%20"))
    try:
        data = _get(url)
    except Exception:
        return None
    athletes = data.get("athletes", [])
    if athletes:
        a = athletes[0]
        return {
            "id": a.get("id"),
            "name": a.get("displayName", name),
            "team": (a.get("teams") or [{}])[0].get("abbreviation", ""),
        }
    return None


def get_player_recent_form(player_name, n_games=5, season=2027):
    """球员近 N 场得分趋势。

    1. 搜索球员 ID
    2. 拉 game log
    3. 取最近 N 场得分
    """
    a = search_athlete(player_name)
    if not a:
        return None
    gamelog = fetch_player_gamelog(a["id"], season)
    if not gamelog:
        return None
    recent = sorted(gamelog, key=lambda x: x["date"], reverse=True)[:n_games]
    pts_list = [g["pts"] for g in recent]
    if not pts_list:
        return None
    avg = sum(pts_list) / len(pts_list)
    trend = "up" if pts_list[0] > avg * 1.15 else ("down" if pts_list[0] < avg * 0.85 else "flat")
    return {"avg_pts": round(avg, 1), "trend": trend, "last_5": pts_list}


if __name__ == "__main__":
    # 测试交易
    print("=== ESPN transactions ===")
    tx = fetch_transactions()
    print(f"交易 {len(tx)} 条（去重后）")
    for t in tx[:3]:
        print(f"  {t['date']} {t['team']} {t['type']}: 入{'+'.join(t['players_in'][:2])} 出{'+'.join(t['players_out'][:2])}")

    # 测试 game log
    print("\n=== ESPN game log ===")
    form = get_player_recent_form("LeBron James")
    if form:
        print(f"LeBron James 近5场: 场均{form['avg_pts']}分 {form['trend']} {form['last_5']}")
    else:
        print("game log 获取失败（本机可能 403，云端可用）")
