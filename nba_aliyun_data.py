# -*- coding: utf-8 -*-
"""nba_aliyun_data — 阿里云函数计算赔率数据接入。

端点：https://jc-official-zgcdfjncsh.cn-hangzhou.fcapp.run（HTTP 触发器，无需认证）
数据：从阿里云函数 jc-official 拉取竞彩官方赔率（让分线/独赢/大小分）

GitHub Secrets: ALIYUN_URL / ALIYUN_ACCOUNT / ALIYUN_PASSWORD
"""
from __future__ import annotations
import json, os, urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(BASE, "nba_aliyun_odds.json")
CACHE_DAYS = 1

ALIYUN_URL = os.environ.get("ALIYUN_URL", "")
ALIYUN_ACCOUNT = os.environ.get("ALIYUN_ACCOUNT", "")
ALIYUN_PASSWORD = os.environ.get("ALIYUN_PASSWORD", "")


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


def fetch_aliyun_odds(date_str=None):
    """拉取阿里云赔率数据。

    返回 {game_key: {spread, total, odds_home, odds_away, mkt_spread}} 或 {}。
    端点未配置或失败返回缓存。
    """
    if not ALIYUN_URL:
        return _load_cache()
    url = ALIYUN_URL if not date_str else f"{ALIYUN_URL}?date={date_str}"
    try:
        req = urllib.request.Request(url, headers={
            "Authorization": f"Basic {ALIYUN_ACCOUNT}:{ALIYUN_PASSWORD}",
            "User-Agent": "Mozilla/5.0",
        })
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        # 阿里云返回 {date, err_get, hist_games, http, matches, ok}
        # 提取 matches 字段（比赛数据）
        if isinstance(data, dict) and "matches" in data:
            data = data["matches"]
        if isinstance(data, dict) and "data" in data:
            data = data["data"]
        _save_cache(data)
        return data
    except Exception:
        return _load_cache()


def get_game_odds(date_str, home_en, away_en):
    """获取单场赔率。

    返回 {spread, total, odds_home, odds_away} 或 None。
    """
    all_odds = fetch_aliyun_odds(date_str)
    if not all_odds:
        return None
    # 阿里云数据可能是 list 或 dict
    games = all_odds if isinstance(all_odds, list) else list(all_odds.values())
    for g in games:
        if not isinstance(g, dict):
            continue
        # 按队名匹配
        home = g.get("home", g.get("home_team", g.get("home_en", "")))
        away = g.get("away", g.get("away_team", g.get("away_en", "")))
        if (home_en.lower() in home.lower() or away_en.lower() in away.lower()) or            (home.lower() in home_en.lower() or away.lower() in away_en.lower()):
            return {
                "spread": g.get("spread", g.get("rangfen", g.get("mkt_spread"))),
                "total": g.get("total", g.get("yszf", g.get("preset_total"))),
                "odds_home": g.get("odds_home", g.get("h", g.get("home_odds"))),
                "odds_away": g.get("odds_away", g.get("a", g.get("away_odds"))),
                "mkt_spread": g.get("mkt_spread", g.get("spread")),
            }
    return None


if __name__ == "__main__":
    if ALIYUN_URL:
        print(f"[aliyun] 端点: {ALIYUN_URL}")
        odds = fetch_aliyun_odds()
        n = len(odds) if isinstance(odds, (list, dict)) else 0
        print(f"[aliyun] 赔率数据: {n} 场")
        if n > 0:
            sample = odds[0] if isinstance(odds, list) else list(odds.values())[0]
            print(f"[aliyun] 样本类型: {type(sample).__name__}")
            if isinstance(sample, dict):
                print(f"[aliyun] 样本 keys: {list(sample.keys())}")
                print(f"[aliyun] 样本内容: {json.dumps(sample, ensure_ascii=False)[:800]}")
            else:
                print(f"[aliyun] 样本内容: {str(sample)[:800]}")
        else:
            print("[aliyun] 无数据（端点不可达或返回空）")
    else:
        print("[aliyun] ALIYUN_URL 未设置")
