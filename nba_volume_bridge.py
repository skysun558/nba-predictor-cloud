# -*- coding: utf-8 -*-
"""nba_volume_bridge — 读取 nba-volume 仓库的预测市场成交量数据，
转成 NBA项目可用的特征：预测市场隐含胜率 + 赛前成交量。

数据源: skysun558/nba-volume (public repo)
  data/pregame.json  — 赛前成交量（按 event 聚合, sides 含各方向 price=隐含胜率 + volume）
  data/volume.json   — 未平仓市场快照

event ticker 格式: KXNBAGAME-26NOV01BKNIND → YYMMDD + 两队缩写
  sides: {TEAM_ABBR: {price: 0.59, volume: 50580}}  price=预测市场隐含胜率
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime

import nba_predict as NP  # 复用 ESPN_ABBR 队名映射

BDL_REPO = "https://github.com/skysun558/nba-volume"
BDL_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "volume_data")
PREGAME_FILE = os.path.join(BDL_DATA_DIR, "pregame.json")
VOLUME_FILE = os.path.join(BDL_DATA_DIR, "volume.json")

# event ticker 解析: KXNBAGAME-26NOV01BKNIND → (date, abbr1, abbr2)
_EVENT_RE = re.compile(r"KXNBAGAME-(\d{2})([A-Z]{3})(\d{2})([A-Z]{3})([A-Z]{3})")
_MONTH_MAP = {"JAN": "01", "FEB": "02", "MAR": "03", "APR": "04",
              "MAY": "05", "JUN": "06", "JUL": "07", "AUG": "08",
              "SEP": "09", "OCT": "10", "NOV": "11", "DEC": "12"}


def parse_event_ticker(ticker: str) -> tuple[str, str, str] | None:
    """KXNBAGAME-26NOV01BKNIND → ('2026-11-01', 'BKN', 'IND')"""
    m = _EVENT_RE.match(ticker)
    if not m:
        return None
    yy, mon, dd, a1, a2 = m.groups()
    mon_num = _MONTH_MAP.get(mon)
    if not mon_num:
        return None
    date_str = f"20{yy}-{mon_num}-{dd}"
    return date_str, a1, a2


def _fetch_github_file(path: str) -> dict | None:
    """用 GitHub API contents endpoint 拉取 nba-volume 仓库文件（raw URL 可能 404）"""
    import urllib.request, base64
    url = f"https://api.github.com/repos/skysun558/nba-volume/contents/{path}"
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/vnd.github.v3+json",
        })
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.load(r)
        content = base64.b64decode(d["content"]).decode("utf-8")
        return json.loads(content)
    except Exception as e:
        print(f"[volume_bridge] GitHub API fetch {path} failed: {e}")
        return None


def fetch_volume_data(max_age_hours: float = 26.0) -> dict:
    """从 nba-volume 仓库拉取 pregame.json + volume.json 到本地。

    优先读本地缓存（BDL_DATA_DIR，超过 max_age_hours 会重新拉），
    返回 {date: [{away, home, ...}]} 的字典。
    pregame.json 数据止于 2026-11-11（上游停更），volume.json 每小时更新——
    未结算市场的 last/bid/ask 作为预测市场概率的活跃来源。
    """
    os.makedirs(BDL_DATA_DIR, exist_ok=True)

    def _stale(path):
        if not os.path.exists(path):
            return True
        try:
            age_h = (datetime.now() - datetime.fromtimestamp(os.path.getmtime(path))).total_seconds() / 3600
            return age_h > max_age_hours
        except Exception:
            return True

    # 拉 pregame.json
    if _stale(PREGAME_FILE):
        data = _fetch_github_file("data/pregame.json")
        if data:
            with open(PREGAME_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        else:
            pass  # pregame 停更不致命，继续走 volume.json

    try:
        with open(PREGAME_FILE, encoding="utf-8") as f:
            pregame = json.load(f)
    except Exception:
        pregame = {"games": []}

    # 拉 volume.json（活跃市场快照，每小时更新）
    vol_data = {}
    if _stale(VOLUME_FILE):
        data = _fetch_github_file("data/volume.json")
        if data:
            with open(VOLUME_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
    try:
        with open(VOLUME_FILE, encoding="utf-8") as f:
            vol_data = json.load(f)
    except Exception:
        vol_data = {}

    # 解析 pregame → 按日期索引（历史概率）
    out: dict[str, list[dict]] = {}
    for g in pregame.get("games", []):
        parsed = parse_event_ticker(g.get("event", ""))
        if not parsed:
            continue
        date_str, abbr1, abbr2 = parsed
        sides = g.get("sides", {})
        p1 = sides.get(abbr1, {}).get("price")
        p2 = sides.get(abbr2, {}).get("price")
        v1 = sides.get(abbr1, {}).get("volume", 0) or 0
        v2 = sides.get(abbr2, {}).get("volume", 0) or 0
        rec = {
            "date": date_str,
            "abbr1": abbr1, "abbr2": abbr2,
            "prob1": p1, "prob2": p2,
            "vol1": v1, "vol2": v2,
            "pregame_volume": g.get("pregame_volume", 0),
            "total_volume": g.get("total_volume", 0),
        }
        out.setdefault(date_str, []).append(rec)

    # 解析 volume.json 活跃市场 → 概率来自 last/bid/ask，未结算才有效
    for m in (vol_data.get("markets") or []):
        ev = m.get("event", "")
        parsed = parse_event_ticker(ev)
        if not parsed or m.get("settled"):
            continue
        date_str, abbr1, abbr2 = parsed
        # last 优先；无 last 用 (bid+ask)/2
        p1 = m.get("last")
        if p1 in (None, "", 0):
            bid, ask = m.get("bid"), m.get("ask")
            try:
                if bid is not None and ask is not None:
                    p1 = (float(bid) + float(ask)) / 2
            except Exception:
                p1 = None
        if p1 in (None, ""):
            continue
        try:
            p1 = float(p1)
        except Exception:
            continue
        if not (0.01 <= p1 <= 0.99):
            continue
        p2 = 1.0 - p1
        v = float(m.get("volume") or 0)
        rec = {
            "date": date_str,
            "abbr1": abbr1, "abbr2": abbr2,
            "prob1": p1, "prob2": p2,          # abbr1 的隐含概率（last/bid/ask）
            "vol1": v, "vol2": 0,
            "pregame_volume": v,
            "total_volume": v,
            "src": "live_market",
        }
        # 覆盖同日同队的 pregame 记录（活跃价 > 历史价）
        lst = out.setdefault(date_str, [])
        dup = [i for i, r in enumerate(lst)
               if {r["abbr1"], r["abbr2"]} == {abbr1, abbr2}]
        for i in dup:
            lst.pop(i)
        lst.append(rec)

    return out


def volume_features_for_game(away: str, home: str, date_str: str,
                           vol_data: dict | None = None) -> dict | None:
    """给单场比赛返回预测市场信号特征。

    返回:
      {
        "poly_away_prob": 0.59,       # 预测市场客胜隐含概率
        "poly_home_prob": 0.41,       # 预测市场主胜隐含概率
        "pregame_volume": 139520,    # 赛前总成交量
        "volume_ratio": 1.76,         # 成交量比 (大成交量=市场分歧大)
      }
    匹配不到返回 None。
    """
    if vol_data is None:
        vol_data = fetch_volume_data()
    if not vol_data:
        return None

    # 标准队名 → 缩写
    away_abbr = _to_abbr(away)
    home_abbr = _to_abbr(home)
    if not away_abbr or not home_abbr:
        return None

    games = vol_data.get(date_str, [])
    for g in games:
        if {g["abbr1"], g["abbr2"]} == {away_abbr, home_abbr}:
            p1, p2 = g["prob1"], g["prob2"]
            v1, v2 = g["vol1"], g["vol2"]
            # 判定哪个 side 是 away
            if g["abbr1"] == away_abbr:
                poly_away, poly_home = p1, p2
            else:
                poly_away, poly_home = p2, p1
            pv = g["pregame_volume"]
            # 成交量比：两侧成交量之比，>1 表示一侧资金更集中
            vol_ratio = (v1 / v2) if v2 > 0 else (v1 if v1 > 0 else 1.0)
            return {
                "poly_away_prob": poly_away,
                "poly_home_prob": poly_home,
                "pregame_volume": pv,
                "volume_ratio": vol_ratio,
            }
    return None


def _to_abbr(team_name: str) -> str | None:
    """标准队名 → 缩写（优先 3 字母，兼容 2 字母旧缩写）"""
    # 先找 3 字母缩写
    for abbr, full in NP.ESPN_ABBR.items():
        if len(abbr) == 3 and full == team_name:
            return abbr
    # 兜底：2 字母旧缩写
    for abbr, full in NP.ESPN_ABBR.items():
        if full == team_name:
            return abbr
    # 直接就是缩写的情况
    if team_name in NP.ESPN_ABBR:
        return team_name
    return None


def format_volume_signal(feat: dict | None, away: str, home: str) -> str:
    """格式化预测市场信号为简报文本行"""
    if not feat:
        return ""
    pa = feat.get("poly_away_prob")
    ph = feat.get("poly_home_prob")
    pv = feat.get("pregame_volume", 0)
    vr = feat.get("volume_ratio", 1.0)
    parts = []
    if pa is not None and ph is not None:
        parts.append(f"预测市场 客{away[:3].upper()}{pa:.0%}/主{home[:3].upper()}{ph:.0%}")
    if pv > 0:
        parts.append(f"赛前成交${pv/1000:.0f}K")
    if vr != 1.0 and vr > 0:
        parts.append(f"资金比{vr:.2f}")
    return " | ".join(parts) if parts else ""
