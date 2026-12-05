# -*- coding: utf-8 -*-
"""nba_aliyun_data 鈥?闃块噷浜戝嚱鏁拌绠楄禂鐜囨暟鎹帴鍏ャ€?

绔偣锛歨ttps://jc-official-zgcdfjncsh.cn-hangzhou.fcapp.run锛圚TTP 瑙﹀彂鍣紝鏃犻渶璁よ瘉锛?
鏁版嵁锛氫粠闃块噷浜戝嚱鏁?jc-official 鎷夊彇绔炲僵瀹樻柟璧旂巼锛堣鍒嗙嚎/鐙耽/澶у皬鍒嗭級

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
    """鎷夊彇闃块噷浜戣禂鐜囨暟鎹€?

    杩斿洖 {game_key: {spread, total, odds_home, odds_away, mkt_spread}} 鎴?{}銆?
    绔偣鏈厤缃垨澶辫触杩斿洖缂撳瓨銆?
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
        # 闃块噷浜戣繑鍥?{date, err_get, hist_games, http, matches, ok}
        # 鎻愬彇 matches 瀛楁锛堟瘮璧涙暟鎹級
        if isinstance(data, dict) and "matches" in data:
            data = data["matches"]
        if isinstance(data, dict) and "data" in data:
            data = data["data"]
        _save_cache(data)
        return data
    except Exception:
        return _load_cache()


def get_game_odds(date_str, home_en, away_en):
    """鑾峰彇鍗曞満璧旂巼銆?

    杩斿洖 {spread, total, odds_home, odds_away} 鎴?None銆?
    """
    all_odds = fetch_aliyun_odds(date_str)
    if not all_odds:
        return None
    # 闃块噷浜戞暟鎹彲鑳芥槸 list 鎴?dict
    games = all_odds if isinstance(all_odds, list) else list(all_odds.values())
    for g in games:
        if not isinstance(g, dict):
            continue
        # 鎸夐槦鍚嶅尮閰?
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
        print(f"[aliyun] 绔偣: {ALIYUN_URL}")
        odds = fetch_aliyun_odds()
        n = len(odds) if isinstance(odds, (list, dict)) else 0
        print(f"[aliyun] 璧旂巼鏁版嵁: {n} 鍦?)
        if n > 0:
            sample = odds[0] if isinstance(odds, list) else list(odds.values())[0]
            print(f"[aliyun] 鏍锋湰绫诲瀷: {type(sample).__name__}")
            if isinstance(sample, dict):
                print(f"[aliyun] 鏍锋湰 keys: {list(sample.keys())}")
                print(f"[aliyun] 鏍锋湰鍐呭: {json.dumps(sample, ensure_ascii=False)[:800]}")
            else:
                print(f"[aliyun] 鏍锋湰鍐呭: {str(sample)[:800]}")
        else:
            print("[aliyun] 鏃犳暟鎹紙绔偣涓嶅彲杈炬垨杩斿洖绌猴級")
    else:
        print("[aliyun] ALIYUN_URL 鏈缃?)
