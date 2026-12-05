# -*- coding: utf-8 -*-
"""nba_aliyun_data — 阿里云赔率数据接入。

数据源：阿里云函数计算（FC）或 API 网关暴露的赔率接口。
凭据：GitHub Secrets ALIYUN_ACCOUNT / ALIYUN_PASSWORD

需要用户提供：
  1. API 端点 URL（阿里云函数计算的 HTTP 触发器地址）
  2. 认证方式（账号密码/token/签名）
  3. 返回格式（JSON/XML）
  4. 数据内容（让分线/独赢赔率/大小分/预设总分）

当前为占位实现，拿到端点后填入 ALIYUN_URL 即可启用。
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(BASE, "nba_aliyun_odds.json")
CACHE_DAYS = 1

# 阿里云端点（拿到后填入）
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


def fetch_aliyun_odds(date_str):
    """拉取阿里云赔率数据。

    返回 {home_team: {spread, total, odds_home, odds_away, mkt_spread}} 或 {}。
    失败返回缓存。
    """
    if not ALIYUN_URL:
        return _load_cache()

    url = f"{ALIYUN_URL}?date={date_str}"
    try:
        req = urllib.request.Request(url, headers={
            "Authorization": f"Basic {ALIYUN_ACCOUNT}:{ALIYUN_PASSWORD}",
            "User-Agent": "Mozilla/5.0",
        })
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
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
    # 按队名匹配（阿里云可能用中文或缩写）
    for team_key, odds in all_odds.items():
        if home_en.lower() in team_key.lower() or away_en.lower() in team_key.lower():
            return odds
    return None


if __name__ == "__main__":
    if ALIYUN_URL:
        print(f"[aliyun] 端点: {ALIYUN_URL}")
        odds = fetch_aliyun_odds("2026-12-05")
        print(f"[aliyun] 赔率数据: {len(odds)} 场")
    else:
        print("[aliyun] ALIYUN_URL 未设置，等用户提供端点")
        print("  提供端点后：export ALIYUN_URL=https://your-function.aliyuncs.com/odds")
