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
        # 新格式（自建 FC 函数）：{"ok":true, "games":[{...赔率明细}], ...}
        if isinstance(data, dict) and isinstance(data.get("games"), list):
            data = data["games"]
        # 旧格式兼容：状态摘要 {date, matches:int, ...} 或 {"data": ...}
        elif isinstance(data, dict) and "data" in data:
            data = data["data"]
        _save_cache(data)
        return data
    except Exception:
        return _load_cache()


def get_game_odds(date_str, home_en, away_en):
    """获取单场赔率。

    返回 {spread, total, odds_home, odds_away, rfsf_home, rfsf_away, dxf_over, dxf_under} 或 None。
    支持英文全名匹配与新格式中文简称（home_cn/away_cn）匹配。
    """
    all_odds = fetch_aliyun_odds(date_str)
    if not all_odds or not isinstance(all_odds, (list, dict)):
        return None
    games = all_odds if isinstance(all_odds, list) else list(all_odds.values())

    # 英文全名 → 中文简称（竞彩页面用纯队名，取 generate_report_html 的 TEAM_CN）
    home_short = away_short = ""
    try:
        from generate_report_html import TEAM_CN as _TCN2
        home_short = _TCN2.get(home_en, "")
        away_short = _TCN2.get(away_en, "")
    except Exception:
        try:
            from nba_daily_report import TEAM_CN
            home_short = TEAM_CN.get(home_en, "")
            away_short = TEAM_CN.get(away_en, "")
        except Exception:
            pass

    for g in games:
        if not isinstance(g, dict):
            continue
        home = str(g.get("home", g.get("home_team", g.get("home_en", ""))) or "")
        away = str(g.get("away", g.get("away_team", g.get("away_en", ""))) or "")
        home_cn_g = str(g.get("home_cn", "") or "")
        away_cn_g = str(g.get("away_cn", "") or "")
        matched = False
        # 英文全名匹配
        if home and away and (home_en.lower() in home.lower() and away_en.lower() in away.lower()):
            matched = True
        # 中文简称匹配（新格式）
        elif home_short and away_short and home_short in home_cn_g and away_short in away_cn_g:
            matched = True
        if matched:
            return {
                "spread": g.get("spread", g.get("rangfen", g.get("mkt_spread"))),
                "total": g.get("total", g.get("yszf", g.get("preset_total"))),
                "odds_home": g.get("odds_home", g.get("h", g.get("home_odds"))),
                "odds_away": g.get("odds_away", g.get("a", g.get("away_odds"))),
                "rfsf_home": g.get("rfsf_home"), "rfsf_away": g.get("rfsf_away"),
                "dxf_over": g.get("dxf_over"), "dxf_under": g.get("dxf_under"),
                "mkt_spread": g.get("mkt_spread", g.get("spread", g.get("rangfen"))),
            }
    return None


if __name__ == "__main__":
    if ALIYUN_URL:
        print(f"[aliyun] 端点: {ALIYUN_URL}")
        odds = fetch_aliyun_odds()
        print(f"[aliyun] 赔率数据: {len(odds) if isinstance(odds, (list, dict)) else 0} 场")
    else:
        print("[aliyun] ALIYUN_URL 未设置")
