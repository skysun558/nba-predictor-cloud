# -*- coding: utf-8 -*-
"""
nba_daily_report.py — NBA 竞彩预测每日简报打包器 + 进化日志
================================================================
把每日流程打包为一条命令（配合 nba_predict.py 使用）：

  # 晨间/14:00 对账 + 进化统计（自动调 nba_predict.py --score）
  python nba_daily_report.py

  # 下午：搜伤病后，一条命令入账+生成三段式简报
  python nba_daily_report.py --predict --injury "雷霆:8.5,魔术:5"

  # 仅用台账已有数据重新生成简报（不重复入账）
  python nba_daily_report.py --report --date 2026-10-28

  # 强制进化分析（校准+信号滚动统计，写 nba_evolution_log.json）
  python nba_daily_report.py --evolve

  # 仅抓取/查看 ESPN BPI 对照胜率（外部模型，不进本模型）
  python nba_daily_report.py --bpi --date 2026-10-30

输出：工作区 nba_report_YYYYMMDD.md（三段式：总表/逐场简析/最终推荐 + 进化简报）
"""
import argparse
import csv
import json
import math
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import nba_predict as NP   # 复用球员级伤病引擎/ESPN 工具 (2026-10-28 优化)
from nba_gate_core import value_signal, ev_pure, ev_tag, calib_ml, EV_LINE_ADMIT, EV_LINE_BREAK, MIN_ODDS, SPREAD_ODDS_ASSUME  # 单一事实源 (2026-10-29 抽取; 2026-11-10 增 calib_ml P 映射)

# 便携化修复 (2026-11-04, 冻结合规·基础设施): 目标电脑若无 tzdata/IANA 数据,
# ZoneInfo 不可用。原回退写死 -4(夏令时), 冬令时(11月~3月)会差 1 小时,
# 导致美东比赛日判定可能错一天。改为按美国 DST 规则动态换算:
#   夏令时 = 3 月第 2 个周日 2:00 ~ 11 月第 1 个周日 2:00
from datetime import tzinfo as _tzinfo, date as _date

class _ETDST(_tzinfo):
    @staticmethod
    def _dst_dates(y):
        mar1, nov1 = _date(y, 3, 1), _date(y, 11, 1)
        start = mar1 + timedelta(days=(6 - mar1.weekday()) % 7 + 7)  # 3月第2个周日
        end = nov1 + timedelta(days=(6 - nov1.weekday()) % 7)        # 11月第1个周日
        return start, end

    def utcoffset(self, dt):
        if dt is None:
            return timedelta(hours=-5)
        d = dt.date() if isinstance(dt, datetime) else dt
        s, e = self._dst_dates(d.year)
        return timedelta(hours=-4 if s <= d < e else -5)

    def dst(self, dt):
        if dt is None:
            return timedelta(0)
        d = dt.date() if isinstance(dt, datetime) else dt
        s, e = self._dst_dates(d.year)
        return timedelta(hours=1) if s <= d < e else timedelta(0)

    def tzname(self, dt):
        return "EDT" if (dt is not None and self.dst(dt)) else "EST"

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:
    ET = _ETDST()

BASE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.environ.get("NBA_LEDGER", os.path.join(BASE, "nba_predictions_log.json"))
EVO = os.path.join(BASE, "nba_evolution_log.json")
ODDS_HISTORY = os.path.join(BASE, "nba_odds_history.json")
SEASONS = ["hf_ats_2024_25.csv", "hf_ats_2025_26.csv", "hf_ats_2026_27.csv"]
SIGMA_DEFAULT = 14.0
LIVE_CAL_N = 75   # 2026-11-04: 实盘置信度分桶达到此样本才进入"可校准"判定(仅展示, 解冻后才动 σ/P)
ESPN_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event=%s"
BPI_CACHE = os.path.join(BASE, "nba_bpi_cache.json")
GATE_RERUN_LOG = os.path.join(BASE, "nba_gate_rerun.json")   # 2026-11-10: 晚间门禁实价复跑日志
JT_TRACK_MD = os.path.join(BASE, "竞彩100元追踪.md")          # 2026-11-10: 投资收益模块数据源 (nba_jc_track 生成)

# 竞彩中文简称 -> 台账/CSV 英文名
CN2EN = {
    "热火": "Miami Heat", "老鹰": "Atlanta Hawks", "奇才": "Washington Wizards",
    "骑士": "Cleveland Cavaliers", "黄蜂": "Charlotte Hornets", "活塞": "Detroit Pistons",
    "76人": "Philadelphia 76ers", "步行者": "Indiana Pacers", "魔术": "Orlando Magic",
    "猛龙": "Toronto Raptors", "尼克斯": "New York Knicks", "公牛": "Chicago Bulls",
    "火箭": "Houston Rockets", "雄鹿": "Milwaukee Bucks", "勇士": "Golden State Warriors",
    "森林狼": "Minnesota Timberwolves", "掘金": "Denver Nuggets", "鹈鹕": "New Orleans Pelicans",
    "马刺": "San Antonio Spurs", "爵士": "Utah Jazz", "雷霆": "Oklahoma City Thunder",
    "独行侠": "Dallas Mavericks", "湖人": "Los Angeles Lakers", "快船": "Los Angeles Clippers",
    "国王": "Sacramento Kings", "灰熊": "Memphis Grizzlies", "开拓者": "Portland Trail Blazers",
    "太阳": "Phoenix Suns", "篮网": "Brooklyn Nets", "凯尔特人": "Boston Celtics",
}
EN2CN = {v: k for k, v in CN2EN.items()}


# ---------------------------------------------------------------- 基础工具
def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default
    return default


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def fair_probs(oa, oh):
    """去水归一：返回 (客队概率, 主队概率)"""
    ra, rh = 1.0 / oa, 1.0 / oh
    s = ra + rh
    return ra / s, rh / s


def run_predict(args):
    """调 nba_predict.py 子命令，返回 (returncode, stdout)"""
    cmd = [sys.executable, os.path.join(BASE, "nba_predict.py")] + args
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=BASE, timeout=300)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


# ---------------------------------------------------------------- 数据采集
def load_csv_rows():
    rows = []
    for fn in SEASONS:
        p = os.path.join(BASE, fn)
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8-sig") as f:
            rows.extend(csv.DictReader(f))
    return rows


def fetch_jingcai():
    """抓 500 网竞彩篮球页（GBK），返回 list[game]；失败返回 []"""
    import urllib.request
    url = "https://trade.500.com/jclq/"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read().decode("gbk", errors="ignore")
    except Exception:
        return []
    pat = re.compile(
        r'<tr class="bet-tb-tr[^"]*"\s+data-homesxname="([^"]+)"\s+data-awaysxname="([^"]+)"\s+'
        r'data-matchdate="([^"]+)"\s+data-matchtime="([^"]+)"\s+data-rangfen="([^"]*)"\s+'
        r'data-yszf="([^"]*)".*?data-matchnum="([^"]+)".*?'
        r'<td class="td td-pei"[^>]*><span>([\d.]+)</span> <span>([\d.]+)</span></td>', re.S)
    games = []
    for m in pat.finditer(html):
        home, away, md, mt, rf, yszf, num, oa, oh = m.groups()
        try:
            g = {
                "num": num, "date": md, "time": mt, "home_cn": home, "away_cn": away,
                "rangfen": float(rf) if rf else None, "total": float(yszf) if yszf else None,
                "odds_away": float(oa), "odds_home": float(oh), "src": "jingcai",
            }
        except ValueError:
            continue
        games.append(g)
    return games


def _jc_leg_odds(num, side):
    """竞彩让分胜负实价 (500网实时, 单进程缓存); 未开售/未收录退回 SPREAD_ODDS_ASSUME
    2026-11-07 用户需求: 组合串赔率须为竞彩实价而非 1.75 假设"""
    try:
        import nba_jc_track as JT
        pair = JT.rfsf_for(num) if num else (None, None)
        v = pair[1] if side == "home" else pair[0]
        if v:
            return v
    except Exception:
        pass
    return SPREAD_ODDS_ASSUME


def fetch_espn_odds_full(date_et, archive=True):
    """ESPN 盘口快照(含 DK 开盘线) → {(away_en, home_en): {...}}；archive=True 时归档到
    nba_odds_history.json (收盘线跟踪: 开盘→当前移动方向的研究数据, 每次抓取存一条)"""
    import urllib.request
    d = date_et.strftime("%Y%m%d")
    url = ("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=" + d)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
    except Exception:
        return {}
    out = {}
    for ev in data.get("events", []):
        comp = ev["competitions"][0]
        odds = comp.get("odds") or []
        if not odds:
            continue
        o = odds[0]
        home = away = None
        for c in comp.get("competitors", []):
            ab = c.get("team", {}).get("abbreviation", "")
            nm = ESPN_ABBR_FULL.get(ab, "")
            if c.get("homeAway") == "home":
                home = nm
            else:
                away = nm
        if not home or not away:
            continue
        try:
            spread = float(o.get("spread")) if o.get("spread") is not None else None
        except (TypeError, ValueError):
            spread = None
        open_spread = None
        ps = o.get("pointSpread") or {}
        try:
            ln = ((ps.get("home") or {}).get("open") or {}).get("line")
            if ln is not None:
                open_spread = float(str(ln).replace("+", ""))
        except (TypeError, ValueError):
            pass
        cur_spread = None
        try:
            ln = ((ps.get("home") or {}).get("close") or {}).get("line")
            if ln is not None:
                cur_spread = float(str(ln).replace("+", ""))
        except (TypeError, ValueError):
            pass
        ou = o.get("overUnder")
        ml = o.get("moneyline") or {}
        mlh = ((ml.get("home") or {}).get("close") or {}).get("odds")
        mla = ((ml.get("away") or {}).get("close") or {}).get("odds")
        out[(away, home)] = {"provider": o.get("provider", {}).get("name", ""),
                             "spread": cur_spread if cur_spread is not None else spread,
                             "open_spread": open_spread, "total": ou,
                             "ml_home": mlh, "ml_away": mla}
    if archive and out:
        try:
            hist = load_json(ODDS_HISTORY, [])
            ts = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
            for (a, h), v in out.items():
                hist.append({"ts": ts, "game_date": date_et.strftime("%Y-%m-%d"),
                             "away": a, "home": h, **v})
            save_json(ODDS_HISTORY, hist[-4000:])
        except Exception:
            pass
    return out


ESPN_ABBR_FULL = {
    "ATL": "Atlanta Hawks", "BOS": "Boston Celtics", "BKN": "Brooklyn Nets",
    "CHA": "Charlotte Hornets", "CHI": "Chicago Bulls", "CLE": "Cleveland Cavaliers",
    "DAL": "Dallas Mavericks", "DEN": "Denver Nuggets", "DET": "Detroit Pistons",
    "GS": "Golden State Warriors", "GSW": "Golden State Warriors", "HOU": "Houston Rockets",
    "IND": "Indiana Pacers", "LAC": "Los Angeles Clippers", "LAL": "Los Angeles Lakers",
    "MEM": "Memphis Grizzlies", "MIA": "Miami Heat", "MIL": "Milwaukee Bucks",
    "MIN": "Minnesota Timberwolves", "NO": "New Orleans Pelicans", "NOP": "New Orleans Pelicans",
    "NY": "New York Knicks", "NYK": "New York Knicks", "OKC": "Oklahoma City Thunder",
    "ORL": "Orlando Magic", "PHI": "Philadelphia 76ers", "PHX": "Phoenix Suns",
    "POR": "Portland Trail Blazers", "SAC": "Sacramento Kings", "SA": "San Antonio Spurs",
    "SAS": "San Antonio Spurs", "TOR": "Toronto Raptors", "UTAH": "Utah Jazz", "UTA": "Utah Jazz",
    "WSH": "Washington Wizards", "WAS": "Washington Wizards",
}


def fetch_espn_odds(date_et):
    """备用：ESPN 记分板取 DraftKings 线（国际盘）"""
    import urllib.request
    d = date_et.strftime("%Y%m%d")
    url = ("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=" + d)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.load(r)
    except Exception:
        return []
    games = []
    abbr_map = {  # ESPN abbreviation -> 英文全名（与台账一致）
        "ATL": "Atlanta Hawks", "BOS": "Boston Celtics", "BKN": "Brooklyn Nets",
        "CHA": "Charlotte Hornets", "CHI": "Chicago Bulls", "CLE": "Cleveland Cavaliers",
        "DAL": "Dallas Mavericks", "DEN": "Denver Nuggets", "DET": "Detroit Pistons",
        "GS": "Golden State Warriors", "GSW": "Golden State Warriors", "HOU": "Houston Rockets",
        "IND": "Indiana Pacers",         "LAC": "Los Angeles Clippers", "LAL": "Los Angeles Lakers",
        "MEM": "Memphis Grizzlies", "MIA": "Miami Heat", "MIL": "Milwaukee Bucks",
        "MIN": "Minnesota Timberwolves", "NO": "New Orleans Pelicans", "NOP": "New Orleans Pelicans",
        "NY": "New York Knicks", "NYK": "New York Knicks", "OKC": "Oklahoma City Thunder",
        "ORL": "Orlando Magic", "PHI": "Philadelphia 76ers", "PHX": "Phoenix Suns",
        "POR": "Portland Trail Blazers", "SAC": "Sacramento Kings", "SA": "San Antonio Spurs",
        "SAS": "San Antonio Spurs", "TOR": "Toronto Raptors", "UTAH": "Utah Jazz", "UTA": "Utah Jazz",
        "WSH": "Washington Wizards", "WAS": "Washington Wizards",
    }
    for ev in data.get("events", []):
        comp = ev["competitions"][0]
        odds = comp.get("odds") or []
        # 2026-11-10 修复(场次源与赔率解耦, 用户批准): 此前 odds 为空直接 continue, 未挂盘口
        # 场次被静默丢弃 → 11-09 的 304/306/309 三场永久缺账(满百预期落空根因)。修复后
        # 无盘口场次照常返回(line/total=None), 盘口由 --pick 侧 espn_odds_for 独立查询,
        # 赛后缺线由 backfill_mkt_spread 从 HF/快照回填
        det, ou = "", None
        if odds:
            o = odds[0]
            det = o.get("details", "") or ""
            ou = o.get("overUnder", None)
        home = away = None
        for c in comp.get("competitors", []):
            ab = c.get("team", {}).get("abbreviation", "")
            nm = abbr_map.get(ab, "")
            if c.get("homeAway") == "home":
                home = nm
            else:
                away = nm
        if not home or not away:
            continue
        # details 如 "ATL -3.5"（让分方缩写, 数值=该队自身让分线, 负=该队让分）
        # 2026-11-03 修复: 原两分支符号写反——主队=让分方时 line_home 应取 val(负) 而非 -val,
        # 客队=让分方时主队受让应取 -val(正); 修复前 espn 兜底源的让分线全反(竞彩未挂盘时首次启用暴露),
        # 与 nba_predict.espn_odds_for 同口径; 另 fav 匹配改 in home_ab 容忍同队多缩写(SA/SAS)
        mm = re.match(r"^(\w+)\s+([+-]?\d+\.5)$", det.strip())
        line_home = None
        if mm and mm.group(1):
            fav = mm.group(1).upper()
            val = float(mm.group(2))
            home_ab = [k for k, v in abbr_map.items() if v == home]
            if home_ab and fav in home_ab:
                line_home = val       # 主队为让分方: details 即主队线(负=让)
            else:
                line_home = -val      # 客队为让分方: 主队受让(正)
        games.append({"num": "-", "date": d, "time": "", "home_cn": EN2CN.get(home, home),
                      "away_cn": EN2CN.get(away, away), "home_en": home, "away_en": away,
                      "rangfen": line_home, "total": ou,
                      "odds_away": None, "odds_home": None, "src": "espn"})
    return games


# ---------------------------------------------------------------- 分析
def season_records(rows26):
    rec = defaultdict(lambda: [0, 0, 0])
    for r in rows26:
        hs, as_ = int(r["home_score"]), int(r["away_score"])
        h, a = r["home_team"], r["away_team"]
        if hs > as_:
            rec[h][0] += 1; rec[a][1] += 1
        else:
            rec[a][0] += 1; rec[h][1] += 1
        rec[h][2] += hs - as_; rec[a][2] += as_ - hs
    return rec


def h2h(team_a, team_b, rows, max_det=3):
    w = [0, 0]
    det = []
    for r in rows:
        h, a = r["home_team"], r["away_team"]
        if {h, a} == {team_a, team_b}:
            hs, as_ = int(r["home_score"]), int(r["away_score"])
            winner = h if hs > as_ else a
            idx = 0 if winner == team_a else 1
            w[idx] += 1
            margin = (hs - as_) if h == team_a else (as_ - hs)
            det.append((r.get("season", ""), r["date_et"][5:10],
                        "主" if h == team_a else "客", margin))
    det.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return w, [f"{d[1]} {d[2]}场 {d[3]:+d}" for d in det[:max_det]]


def match_ledger(ledger, date_et):
    return [r for r in ledger if r.get("game_date") == date_et.strftime("%Y-%m-%d")]


def fetch_espn_bpi(date_et, force=False):
    """ESPN BPI 对照数据 (2026-10-31): 单场 summary 端点 predictor.gameProjection
    = ESPN Matchup Predictor 模型胜率%（与中文媒体搬运的"ESPN 预测胜率"同源）。
    用途：简报①总表/②简析的外部模型对照列，不进本模型/门禁（参数冻结令不受影响）。
    缓存 nba_bpi_cache.json: {美东日期: {"客||主": {away,home,ts}}}，
    同日每场 1 小时内复用；单场抓取失败保留旧值，全失败不覆盖缓存。"""
    key = date_et.isoformat()
    cache = load_json(BPI_CACHE, {})
    day = cache.get(key) or {}
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    def _fresh(v):
        try:
            return v.get("ts") and (now - datetime.fromisoformat(v["ts"])) < timedelta(hours=1)
        except Exception:
            return False
    if not force and day and all(_fresh(v) for v in day.values()):
        return day
    out = {}
    try:
        sb = NP.espn_get(NP.ESPN_SB % NP.espn_date(date_et))
    except Exception as e:
        print(f"[bpi] scoreboard failed: {e}; fall back to cache")
        return day
    for e in sb.get("events", []):
        try:
            comp = e["competitions"][0]
            anm = hnm = None
            for c in comp["competitors"]:
                nm = NP.ESPN_ABBR.get(c["team"]["abbreviation"], c["team"]["name"])
                if c["homeAway"] == "home":
                    hnm = nm
                else:
                    anm = nm
            if not (anm and hnm):
                continue
            pred = comp.get("predictor")
            if not pred:      # 记分板通常无 predictor, 退回单场 summary 端点
                pred = NP.espn_get(ESPN_SUMMARY % e["id"]).get("predictor")
            if not pred:
                continue
            ph = (pred.get("homeTeam") or {}).get("gameProjection")
            pa = (pred.get("awayTeam") or {}).get("gameProjection")
            if ph is None or pa is None:
                continue
            out[f"{anm}||{hnm}"] = {"away": round(float(pa), 1),
                                    "home": round(float(ph), 1),
                                    "ts": datetime.now(timezone.utc).replace(tzinfo=None).isoformat()}
        except Exception:
            continue
    if out:
        day.update(out)      # 单场失败时保留旧值
        cache[key] = day
        for k in sorted(cache.keys())[:-10]:   # 只留最近 10 个比赛日
            del cache[k]
        save_json(BPI_CACHE, cache)
    return day


def bpi_note(x, bpi):
    """②节 ESPN BPI 对照句：三方（模型/机构/ESPN）方向与偏差的大白话标注"""
    b = (bpi or {}).get(f'{x["away_en"]}||{x["home_en"]}')
    if not b:
        return None
    bph = b["home"] / 100.0
    fav = lambda t: x["home_cn"] if t >= 0.5 else x["away_cn"]
    d_me = x["p_home"] - bph          # 模型 - ESPN (主队视角)
    d_ei = bph - x["p_fair_home"]     # ESPN - 机构
    if fav(x["p_home"]) != fav(bph):
        note = f'ESPN 站{fav(bph)}一边，与模型相左（差 {abs(d_me) * 100:.0f}pp）——三方分歧，谨慎参考'
    elif abs(d_ei) >= 0.10:
        note = f'ESPN 比机构更看好{fav(bph)}（差 {abs(d_ei) * 100:.0f}pp）'
    elif abs(d_me) >= 0.10:
        note = f'ESPN 比模型更看好{fav(bph)}（差 {abs(d_me) * 100:.0f}pp）'
    else:
        note = "三方同向"
    return f'- ESPN BPI：{x["away_cn"]} {b["away"]:.0f}% / {x["home_cn"]} {b["home"]:.0f}%——{note}'


def enrich(games, ledger_day, rows, rec26, injuries, sigma, inj_audit=None, espn_open=None):
    """合并 竞彩/ESPN 数据 + 台账预测 + H2H/战绩，输出分析行"""
    inj_audit = inj_audit or {}
    espn_open = espn_open or {}
    out = []
    for g in games:
        home_en = CN2EN.get(g["home_cn"], g["home_cn"])
        away_en = CN2EN.get(g["away_cn"], g["away_cn"])
        rec = next((r for r in ledger_day
                    if r.get("home") == home_en and r.get("away") == away_en), None)
        if not rec:
            continue
        margin = rec.get("margin", 0.0)                      # 模型：主队净胜（主视角）
        p_home = rec.get("p_home", 50.0) / 100.0
        line_home = g.get("rangfen")                          # 竞彩让分线（主视角，负=让）
        mkt_margin = -line_home if line_home is not None else None
        div = (margin - mkt_margin) if mkt_margin is not None else None
        oa, oh = g.get("odds_away"), g.get("odds_home")
        if oa and oh:
            pa, ph = fair_probs(oa, oh)
        else:
            pa, ph = 1 - p_home, p_home
        edge = p_home - ph                                    # 模型-机构（主队视角, pp/100）
        # 让分覆盖（推荐方向那侧）
        cov_home = norm_cdf((margin + line_home) / sigma) if line_home is not None else None
        cov_away = (1 - cov_home) if cov_home is not None else None
        # 信号分类
        if div is not None and div <= -3:
            sig = "fade"       # 模型看低主队（客队覆盖强信号）
        elif div is not None and div >= 3:
            sig = "fade_home"  # 模型看高主队
        else:
            sig = "neutral"
        # 2026-12 审计: 删除 ×1.10/×0.75/封顶 等拍脑袋乘子。
        # cov_adj 必须是被选侧的真实正态覆盖概率; 方向偏好只进星级展示, 不进 EV。
        cov_adj = max(cov_home, cov_away) if cov_home is not None else None
        # 星级：看低信号最强可给三星；看高方向打折最多两星；模型翻向冷门方=博冷🎲
        mkt_fav_home = ph >= 0.5
        model_fav_home = p_home >= 0.5
        if sig == "fade":
            stars = "⭐⭐⭐" if (cov_adj or 0) >= 0.60 else "⭐⭐"
        elif sig == "fade_home":
            # 2026-11-10 解封校准③(用户批准): 看高档恒 ⭐。实盘依据(n=24): |edge|≥0.08 的
            # "强看高"⭐⭐子集覆盖仅 9/18(50%), 弱看高⭐子集反而 5/6(83%) — 模型 edge 越大
            # 越过度自信(与足球侧同构); ⭐⭐ 档 90% 由看高构成致全档 10/20=50%。
            # 降星后 ⭐⭐ 仅剩 fade 低覆盖/超额价值场, 星级与信号桶耦合解耦。200 场复检
            stars = "⭐"
        elif abs(edge) >= 0.08 and mkt_fav_home != model_fav_home:
            stars = "🎲"     # 模型站到机构冷门方 = 真博冷
        elif edge >= 0.08:
            # 模型比机构更看好热门主队 → 超额价值(热门方向)
            stars = "⭐⭐⭐" if p_home >= 0.75 else "⭐⭐"
        elif edge <= -0.08:
            # 模型比机构更看好热门客队 → 超额价值
            stars = "⭐⭐⭐" if p_home <= 0.25 else "⭐⭐"
        else:
            stars = "⭐"
        hw, hl, hd = rec26.get(home_en, [0, 0, 0])
        aw, al, ad = rec26.get(away_en, [0, 0, 0])
        hw2 = h2h(away_en, home_en, rows)
        # 伤停文本: 优先读台账随预测入账的球员级审计(数据跟预测走), 命令行参数兑底
        e_audit = rec.get("inj_audit") or {}
        inj_bits = []
        for side, team_en in (("客", away_en), ("主", home_en)):
            key = "away" if side == "客" else "home"
            det = e_audit.get(key) or inj_audit.get(team_en)
            if det:
                def _f(d):
                    if isinstance(d, dict):
                        tag = "（%s）" % d["src"] if d.get("src") and d.get("src") != "手工" else ""
                        return "%s[%s]%.1f%s" % (d.get("player", ""), d.get("status", ""), d.get("pts", 0.0), tag)
                    return "%s[%s]%.1f" % (d[0], d[1], d[3])
                inj_bits.append("%s队伤停: %s" % (side, ", ".join(_f(d) for d in det)))
            elif injuries.get(team_en):
                inj_bits.append("%s队伤病调整 -%.1f" % (side, injuries[team_en]))
        inj_txt = "；".join(inj_bits) if inj_bits else "无重大新增"
        roster_txt = rec.get("roster_desc") or ""
        # 收盘线跟踪: DK 开盘/当前 (ESPN), 与竞彩线并列展示
        eo = (espn_open or {}).get((away_en, home_en)) or {}
        out.append({**g, "home_en": home_en, "away_en": away_en, "margin": margin,
                    "p_home": p_home, "p_fair_home": ph, "edge": edge, "div": div,
                    "line_home": line_home, "cov_home": cov_home, "cov_away": cov_away,
                    "cov_adj": cov_adj, "sig": sig, "stars": stars, "pick": rec.get("pick", False),
                    "pick_dir": rec.get("pick_dir", ""), "pick_desc": rec.get("pick_desc", ""),
                    "mkt_total": rec.get("mkt_total"),
                    "pred_total": rec.get("total"), "inj_txt": inj_txt,
                    "roster_txt": roster_txt,
                    "dk_open": eo.get("open_spread"), "dk_cur": eo.get("spread"),
                    "home_rec": f"{hw}胜{hl}负 净胜{hd:+d}", "away_rec": f"{aw}胜{al}负 净胜{ad:+d}",
                    "h2h": hw2,
                    # 四维度字段
                    "home_score": rec.get("home_score"), "away_score": rec.get("away_score"),
                    "confidence": rec.get("confidence"), "sd_dynamic": rec.get("sd_dynamic"),
                    "fused_prob": rec.get("fused_prob"),
                    "conf_sigma": rec.get("conf_sigma")})
    return out


def p_model_high(p_home, edge):
    return (p_home >= 0.75) or (p_home < 0.5 and edge <= -0.08)


CN2EN_T = CN2EN  # 透传别名


def rec_direction(x):
    """总表'推荐'列：pick 场带⭐前缀；看高方向注明打折；博冷=模型翻向冷门方"""
    side = x["home_cn"] if x["p_home"] >= 0.5 else x["away_cn"]
    if x["pick"] and x.get("pick_dir"):
        # 2026-11-05 修复(自生产版移植): 让分推荐方向以 pick_desc 实际方向为准——fade 场模型胜率站主队
        # 但推荐客队让分覆盖, 原 p_home 阈值会把方向显示反 (总表⭐勇士胜 vs ③热火+6.5 矛盾, 误导下注)
        d = (x.get("pick_desc") or "").split("覆盖盘口")[0].strip()
        if x["pick_dir"] == "让分" and d:
            return f'⭐{d}[让分]'
        return f'⭐{side}胜[{x["pick_dir"]}]'
    if x["sig"] == "fade_home":
        return f'倾向{side}胜(看高)'
    if x["stars"] == "🎲":
        return f'🎲{side}胜(模型反转)'
    return f'{side}胜'


# ---------------------------------------------------------------- 简报生成
def star_sort_key(x):
    order = {"⭐⭐⭐": 0, "⭐⭐": 1, "🎲": 3, "⭐": 2}
    return (order.get(x["stars"], 9), -abs(x["edge"]))


def generate_visual_card(date_et, analyzed):
    """生成纸本纪事风格视觉卡片 (HTML)。

    与 md 简报互补: md 是唯一事实源, 此卡片是视觉呈现层。
    包含: 预测总表 + 最优选择行 (推荐 + 理由)。
    """
    bt = date_et.strftime("%Y-%m-%d")
    bj = (date_et + timedelta(days=1)).strftime("%m-%d")

    # 排序: 按置信分降序
    sorted_games = sorted(analyzed, key=lambda x: -x.get("conf_score", 0) if isinstance(x.get("conf_score"), (int, float)) else 0)

    # 表格行（四维度）
    rows_html = []
    for x in sorted_games:
        away_cn = x.get("away_cn", x.get("away", ""))
        home_cn = x.get("home_cn", x.get("home", ""))
        p_home = x.get("p_home", 50) or 50
        p_away = 100 - p_home
        margin = x.get("margin", 0) or 0
        total = x.get("pred_total") or x.get("mkt_total") or "—"
        # 预测比分
        t = total if isinstance(total, (int, float)) else 230
        hs = round((t + margin) / 2)
        as_ = round((t - margin) / 2)
        # 信心
        abs_m = abs(margin)
        if abs_m >= 10: conf = "高"
        elif abs_m >= 5: conf = "中"
        else: conf = "低"
        # 多源共识
        fused = x.get("fused_prob")
        if fused:
            consensus = "三源同向" if len(fused.get("sources", {})) == 3 else "双源"
            for v in fused.get("sources", {}).values():
                if v < 0.5:
                    pass
            dirs = [v >= 0.5 for v in fused.get("sources", {}).values()]
            if len(dirs) >= 2 and len(set(dirs)) == 1:
                consensus = "三源同向" if len(dirs) == 3 else "双源同向"
            else:
                consensus = "源间分歧"
            fused_s = f"{fused['fused']:.0%}"
        else:
            consensus = "待接入"
            fused_s = "—"
        rows_html.append(
            f"<tr><td>{away_cn} @ {home_cn}</td>"
            f"<td>{away_cn} {as_}:{hs} {home_cn}</td>"
            f"<td>{margin:+.1f}</td>"
            f"<td>{conf}</td>"
            f"<td>{fused_s}（{consensus}）</td></tr>"
        )

    # 最优选择: 置信分最高的一场
    best = sorted_games[0] if sorted_games else None
    best_html = ""
    if best:
        away_cn = best.get("away_cn", best.get("away", ""))
        home_cn = best.get("home_cn", best.get("home", ""))
        p_home = best.get("p_home", 50)
        p_away = 100 - p_home
        margin = best.get("margin", 0)
        stars = best.get("stars", "")
        sig = best.get("sig", "")
        div = best.get("div")
        # 推荐方向
        fav = home_cn if p_home > 50 else away_cn
        fav_en = best.get("home_en", "") if p_home > 50 else best.get("away_en", "")
        # 理由
        reasons = []
        if p_home >= 65 or p_away >= 65:
            reasons.append(f"校准后胜率 {max(p_home, p_away):.0f}%，高置信")
        if div is not None and abs(div) >= 3:
            if div <= -3:
                reasons.append(f"模型比市场更看好{fav} {abs(div):.1f} 分（看低热门，强信号）")
            elif div >= 3:
                reasons.append(f"模型比市场更看好{fav} {abs(div):.1f} 分（看高方向）")
        if sig == "fade":
            reasons.append("fade 信号（回测 76% 命中率）")
        if not reasons:
            reasons.append(f"与市场方向一致，置信分 {best.get('conf_score', 0):.2f}")
        reason_text = "；".join(reasons)

        # 分池台账信息（甜点区/逆行区/让分delta/盘口比对）
        pool_html = ""
        try:
            from nba_pool_ledger import load as _pl_load, brief_lines as _pl_brief
            _pl = _pl_load()
            _pl_legs = _pl.get("legs", [])
            _pl_today = [l for l in _pl_legs if l.get("date") == bt and l.get("status") == "pending"]
            _sweet = [l for l in _pl_today if l.get("sweet") and not l.get("contra")]
            _contra = [l for l in _pl_today if l.get("contra")]
            _spr = [l for l in _pl_today if l.get("spread_pool") == "bet" and not l.get("sweet")]
            if _sweet or _contra or _spr:
                pool_html = '<h3>分池台账</h3>'
                if _sweet:
                    pool_html += f'<p><strong>甜点区</strong> {len(_sweet)} 腿（方向命中 75.6%，重点推荐）</p>'
                    for l in _sweet[:3]:
                        nm = l["home"] if l["side"] == "home" else l["away"]
                        gap = l.get("dk_gap")
                        gap_s = ""
                        if gap:
                            if gap[1] > 0.02:
                                gap_s = f"（竞彩高{gap[1]:.2f}·配额减）"
                            elif gap[1] < -0.02:
                                gap_s = f"（竞彩低{abs(gap[1]):.2f}·红利）"
                        pool_html += f'<p>  {nm} @{l.get("odds_ml",0):.2f}｜DK公平{gap[0] if gap else "—"}{gap_s}</p>'
                if _spr:
                    pool_html += f'<p><strong>让分观察池</strong> {len(_spr)} 腿（delta∈[1.5,4.5]，ATS 69%）</p>'
                if _contra:
                    pool_html += f'<p><strong>逆行区</strong> {len(_contra)} 腿（只记账不下注，方向 50%）</p>'
        except Exception:
            pass

        _t = total if isinstance(total, (int, float)) else 230
        _as = round((_t - margin) / 2)
        _hs = round((_t + margin) / 2)
        best_html = f"""
  <h3>最优选择</h3>
  <p><strong>{away_cn} @ {home_cn}</strong> → 推荐 <strong>{fav}</strong></p>
  <p>【方向】{fav} 胜率 {max(p_home, p_away):.0f}%</p>
  <p>【幅度】预测让分 {margin:+.1f}｜预测比分 {away_cn} {_as}:{_hs} {home_cn}</p>
  <p>【信心】{'高' if abs(margin)>=10 else '中' if abs(margin)>=5 else '低'}</p>
  <p>【多源共识】{fused_s if best.get('fused_prob') else '待接入'}</p>
  <p>理由：{reason_text}</p>
  {pool_html}
"""

    card = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NBA 预测简报 · {bj}</title>
<style>
:root {{
  --vc-bg: #FBF9F3; --vc-page: #F3EFE4; --vc-panel: #F3F3EC;
  --vc-ink: #2C3330; --vc-ink-2: #6D756E; --vc-line: #C9C9BB;
  --vc-accent: #52634D; --vc-accent-2: #A77543; --vc-accent-soft: #DCE4D5;
  --vc-on-accent: #FBF9F3; --vc-radius: 2px; --vc-pad: 32px;
  --vc-fs-h1: 28px; --vc-lh-h1: 36px; --vc-fs-h2: 21px; --vc-lh-h2: 30px;
  --vc-fs-h3: 17px; --vc-lh-h3: 26px; --vc-fs-body: 14px; --vc-lh-body: 22px;
  --vc-fs-xs: 11px; --vc-lh-xs: 17px;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --vc-bg: #171E25; --vc-page: #0F141A; --vc-panel: #1D262B;
    --vc-ink: #E8DDCA; --vc-ink-2: #B5B5A6; --vc-line: #444A46;
    --vc-accent: #A5B58B; --vc-accent-2: #C38A5A; --vc-accent-soft: #28352F;
    --vc-on-accent: #0F141A;
  }}
}}
body {{ margin: 0; padding: 24px; background: var(--vc-page); }}
.vc-body {{ max-width: 760px; margin: 0 auto;
  font-family: Inter, 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif;
  font-size: var(--vc-fs-body); line-height: var(--vc-lh-body); color: var(--vc-ink); }}
.vc-body .card {{ background: var(--vc-bg); border: 1px solid var(--vc-line);
  border-radius: var(--vc-radius); padding: var(--vc-pad); margin: 10px 0; }}
.vc-body h2 {{ font-family: Georgia, 'Noto Serif SC', serif; font-size: var(--vc-fs-h2);
  line-height: var(--vc-lh-h2); font-weight: 600; margin: 0 0 0.5em; }}
.vc-body h3 {{ font-family: Georgia, 'Noto Serif SC', serif; font-size: var(--vc-fs-h3);
  line-height: var(--vc-lh-h3); font-weight: 600; margin: 1.1em 0 0.5em; }}
.vc-body p {{ margin: 0.5em 0; }}
.vc-body table {{ width: 100%; border-collapse: collapse; margin: 0.8em 0; font-size: 0.92em; }}
.vc-body th, .vc-body td {{ border: 1px solid color-mix(in srgb, currentColor 22%, transparent);
  padding: 7px 10px; text-align: left; }}
.vc-body th {{ background: color-mix(in srgb, currentColor 8%, transparent); font-weight: 600; }}
.vc-body strong {{ font-weight: 650; }}
</style>
</head>
<body>
<div class="vc-body">
<section class="card">
  <h2>NBA 预测简报 · 北京 {bj}</h2>
  <p>模型 v1.0 + 训练闭环校准</p>
  <table>
    <tr><th>对阵</th><th>预测比分</th><th>让分</th><th>信心</th><th>多源共识</th></tr>
    {''.join(rows_html)}
  </table>
  {best_html}
</section>
</div>
</body>
</html>"""
    return card


def build_report(date_et, rows_analyzed, evo_text, injuries, bpi=None):
    bt = date_et.strftime("%Y-%m-%d")
    bj = (date_et + timedelta(days=1)).strftime("%m-%d")
    L = []
    # 预测市场信号数据（nba-volume 仓库, 失败降级为空）
    vol_data = {}
    try:
        from nba_volume_bridge import fetch_volume_data, volume_features_for_game, format_volume_signal
        vol_data = fetch_volume_data()
    except Exception:
        pass
    L.append(f"# 🏀 NBA 竞彩预测简报 · 美东 {bt} / 北京 {bj} 晨\n")
    src = rows_analyzed[0]["src"] if rows_analyzed else "espn"
    # 批次版本诚实标注: 台账 entry 的 model_version (v1.0 封装起入账);
    # 旧批次无戳 → 注明预测为旧口径, 简报渲染层 (星级/EV/投资收益) 仍是当前代码
    _bvs = sorted({x.get("model_version") for x in rows_analyzed if x.get("model_version")})
    if _bvs:
        _ver = "、".join(_bvs) + "（封装冻结版；参数变更须确认）"
    else:
        _ver = NP.MODEL_VERSION + "（本批次预测入账早于封装，分差/胜率为旧口径；星级/EV/投资收益为新口径）"
    L.append(f"> 模型版本：**{_ver}**｜"
              f"数据源：模型 nba_predict.py（收盘评分先验+ESPN 日更动态状态+球员级伤病+休赛期阵容修正+行程/背靠背）｜"
              f"赔率/让分线：{'500网竞彩' if src == 'jingcai' else 'ESPN/DraftKings（竞彩未抓到，备用源）'}"
              f"｜盘口移动：ESPN/DK 开盘→当前｜交手与战绩：HF 数据集+ESPN 近 4 日"
              f"｜ESPN BPI：外部阵容级模型胜率对照（不进本模型）\n")

    # ---- ① 总表
    L.append("## ① 预测总表\n")
    L.append("| 编号 | 对阵（客 @ 主） | 独赢赔率 客/主 | 机构胜率 | 模型胜率 | ESPN BPI | 近两季交手 | 推荐 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for x in sorted(rows_analyzed, key=lambda r: r["num"]):
        oa = f'{x["odds_away"]:.2f}' if x.get("odds_away") else "-"
        oh = f'{x["odds_home"]:.2f}' if x.get("odds_home") else "-"
        b = (bpi or {}).get(f'{x["away_en"]}||{x["home_en"]}')
        bpi_s = (f'{x["away_cn"]}{b["away"]:.0f}% / {x["home_cn"]}{b["home"]:.0f}%'
                 if b else "-")
        L.append(f'| {x["num"]} | {x["away_cn"]} @ {x["home_cn"]} | {oa} / {oh} '
                 f'| {x["away_cn"]}{(1-x["p_fair_home"]):.0%} / {x["home_cn"]}{x["p_fair_home"]:.0%} '
                 f'| {x["away_cn"]}{(1-x["p_home"]):.0%} / {x["home_cn"]}{x["p_home"]:.0%} '
                 f'| {bpi_s} '
                 f'| {x["away_cn"]} {x["h2h"][0][0]}-{x["h2h"][0][1]} {x["home_cn"]} | {rec_direction(x)} {x["stars"]} |')
    L.append("")

    # ---- ② 逐场简析（四维度：方向+幅度+信心+多源共识）
    L.append("## ② 逐场简析（四维度）\n")
    for x in sorted(rows_analyzed, key=lambda r: r["num"]):
        # ---- 维度1: 方向 ----
        p_home = x.get("p_home", 50) or 50
        p_away = 100 - p_home
        if p_home >= 65:
            direction = f"主队 {x['home_cn']}（{p_home:.0f}%）"
        elif p_away >= 65:
            direction = f"客队 {x['away_cn']}（{p_away:.0f}%）"
        elif p_home >= 55:
            direction = f"主队 {x['home_cn']} 偏热（{p_home:.0f}%）"
        elif p_away >= 55:
            direction = f"客队 {x['away_cn']} 偏热（{p_away:.0f}%）"
        else:
            direction = f"均势（主{p_home:.0f}% / 客{p_away:.0f}%）"

        # ---- 维度2: 幅度 ----
        margin = x.get("margin", 0) or 0
        total = x.get("pred_total") or x.get("mkt_total") or "—"
        hs = x.get("home_score")
        as_ = x.get("away_score")
        if hs is not None and as_ is not None:
            score_s = f"预测比分 {x['away_cn']} {as_} : {hs} {x['home_cn']}"
        else:
            # 从 margin+total 推算
            t = total if isinstance(total, (int, float)) else 230
            m = margin
            _hs = round((t + m) / 2)
            _as = round((t - m) / 2)
            score_s = f"预测比分 {x['away_cn']} {_as} : {_hs} {x['home_cn']}"
        margin_s = f"预测让分 {x['away_cn']}{'赢' if margin < 0 else '输'} {abs(margin):.1f} 分"

        # ---- 维度3: 信心 ----
        conf = x.get("confidence")
        sd_dyn = x.get("sd_dynamic")
        if conf == "高":
            conf_s = f"信心 高（σ={sd_dyn or 11:.0f}，大分差方向明确）"
        elif conf == "中":
            conf_s = f"信心 中（σ={sd_dyn or 13:.0f}，方向较明确）"
        elif conf == "低":
            conf_s = f"信心 低（σ={sd_dyn or 16:.0f}，均势场方向模糊）"
        else:
            abs_m = abs(margin)
            if abs_m >= 10:
                conf_s = f"信心 高（σ=11，大分差方向明确）"
            elif abs_m >= 5:
                conf_s = f"信心 中（σ=13，方向较明确）"
            else:
                conf_s = f"信心 低（σ=16，均势场方向模糊）"

        # ---- 维度4: 多源共识 ----
        fused = x.get("fused_prob")
        if fused:
            fp = fused["fused"]
            srcs = fused.get("sources", {})
            ws = fused.get("weights", {})
            src_names = {"jc": "竞彩", "dk": "DK", "poly": "预测市场"}
            src_parts = [f"{src_names.get(k,k)} {v:.0%}" for k, v in srcs.items()]
            w_parts = [f"{src_names.get(k,k)} {v:.0%}" for k, v in ws.items()]
            consensus = "共识" if len(srcs) >= 2 else "单源"
            # 三源方向一致性
            if len(srcs) >= 2:
                dirs = [v >= 0.5 for v in srcs.values()]
                if len(set(dirs)) == 1:
                    consensus = "三源同向（强共识）" if len(srcs) == 3 else "双源同向"
                else:
                    consensus = "源间分歧（谨慎）"
            fused_s = f"多源共识 {consensus}（融合主胜 {fp:.0%}｜{' '.join(src_parts)}｜权重 {' '.join(w_parts)}）"
        else:
            fused_s = "多源共识 待接入（下次入账填充）"

        # ---- 汇总输出 ----
        L.append(f'**{x["num"]} {x["away_cn"]} @ {x["home_cn"]}**（开球 {x["time"]}）')
        L.append(f'- 【方向】{direction}')
        L.append(f'- 【幅度】{margin_s}｜{score_s}')
        L.append(f'- 【信心】{conf_s}')
        L.append(f'- 【多源共识】{fused_s}')
        # 补充信息
        h2hw, h2hd = x["h2h"]
        L.append(f'- 近况：{x["away_en"]} {x["away_rec"]}；{x["home_en"]} {x["home_rec"]}')
        L.append(f'- 近两季交手：{x["away_en"]} {h2hw[0]} 胜 - {x["home_en"]} {h2hw[1]} 胜'
                 + (f"（最近：{'；'.join(h2hd)}）" if h2hd else ""))
        L.append(f'- 伤停/赛程：{x["inj_txt"]}')
        if x.get("roster_txt"):
            L.append(f'- {x["roster_txt"]}')
        # 盘口 + 线移
        line_s = f'让分线 {x["home_cn"]} {"-" if x["line_home"] < 0 else "+"}{abs(x["line_home"])}，' \
            if x["line_home"] is not None else ""
        move_s = ""
        if x.get("dk_open") is not None and x.get("dk_cur") is not None:
            dmv = x["dk_cur"] - x["dk_open"]
            if abs(dmv) >= 0.5:
                direction_m = "线向主队移动" if dmv < 0 else "线向客队移动"
                move_s = f'；DK 开盘 {x["dk_open"]:+.1f} → 当前 {x["dk_cur"]:+.1f}（{direction_m}）'
            else:
                move_s = f'；DK 开盘 {x["dk_open"]:+.1f} → 当前 {x["dk_cur"]:+.1f}（无明显移动）'
        tot_s = f'预设总分 {x["total"]}' if x.get("total") else ""
        L.append(f'- 盘口：{line_s}{tot_s}{move_s}')
        # 定价分歧
        div_txt = ""
        if x["div"] is not None:
            if x["div"] <= -3:
                div_txt = f"模型比机构更看好{x['away_cn']} {abs(x['div']):.1f} 分（看低热门，强信号）"
            elif x["div"] >= 3:
                div_txt = f"模型比机构更看好{x['home_cn']} {abs(x['div']):.1f} 分（看高方向）"
            else:
                div_txt = "模型与机构定价基本一致"
        if div_txt:
            L.append(f'- 定价：{div_txt}')
        L.append("")

    # ---- ②b 分池台账（甜点区/逆行区/让分delta/盘口比对）
    try:
        from nba_pool_ledger import brief_lines as _pool_brief
        _pool_lines = _pool_brief(bt)
        if _pool_lines and _pool_lines != ["【今日】台账空"]:
            L.append("## ②b 分池台账（四条规则）\n")
            L.append("规则：胜负=甜点优先+排除diff>10pp｜让分=delta∈[1.5,4.5]｜逆行=只记账｜反向=不用\n")
            for ln in _pool_lines:
                L.append(ln)
            L.append("")
    except Exception:
        pass

    # ---- ③ 最终推荐（2026-11-07 用户定稿: 主力+配料组合结构）
    # 规则四条: ①⭐⭐⭐=主力腿(核心盈利腿) ②⭐场仅可作串关配料腿且方向胜率≥75%
    #          ③大分差⭐(预测分差≥10)让分腿覆盖≥58%可跟 ④⭐独赢单注一律不推(结构性负期望)
    L.append("## ③ 今日最终推荐\n")
    # 价值日判定 (2026-10-29 盈利导向): 无价值信号日明确降级, 宁缺毋滥
    # 判定逻辑统一走 nba_gate_core.value_signal (单一事实源, 与门禁/回测同口径)
    val_bits = [f"{x['num']}{value_signal(x)}" for x in rows_analyzed if value_signal(x)]
    if val_bits:
        L.append(f"**价值日判定**：{len(val_bits)} 场价值信号（{'、'.join(val_bits)}），按正常强度参考推荐。\n")
    else:
        L.append("**价值日判定**：无 ≥8pp 分歧、无看低信号 —— **清淡日**，以下组合仅供结构参考，"
                  "**不建议跟单**（宁缺毋滥是盈利纪律，下注前以 NBA价值门禁.bat 裁决为准）。\n")
    pool = sorted(rows_analyzed, key=star_sort_key)

    def leg_odds(x):
        return (x["odds_home"] if x["p_home"] > 0.5 else x["odds_away"]) or 1.75

    def leg_p(x):
        return x["p_home"] if x["p_home"] > 0.5 else 1 - x["p_home"]

    def ev_pick(x):
        """EV = 校准口径概率×赔率: 概率经 calib_ml P 映射 (2026-11-10 解封校准)
        让分腿覆盖概率不受影响 (已由 σ=14 校准良好); 展示用命中概率 eff_p 保持原口径"""
        return ev_pure(calib_ml(leg_p(x)), leg_odds(x))

    def eff_p(x):
        """命中口径概率: 看高方向按回测可靠性打折"""
        return leg_p(x) * (0.75 if x["sig"] == "fade_home" else 1.0)

    def leg(x):
        if x["p_home"] > 0.5:
            return f'{x["home_cn"]}胜', (x["odds_home"] or 1.75), x["p_home"]
        return f'{x["away_cn"]}胜', (x["odds_away"] or 1.75), 1 - x["p_home"]

    def leg_tier(x):
        """2026-11-07 组合结构分层: ⭐⭐⭐主力 / 大分差⭐ / 参考"""
        if x["stars"] == "⭐⭐⭐":
            return "⭐⭐⭐主力"
        if x["stars"] == "⭐" and abs(x["margin"]) >= 10 and (x.get("cov_adj") or 0) >= 0.58:
            return "大分差⭐"
        return "参考"

    L.append("**让分串**（主战场：让分盘 1.75~1.90 保本需 57~59% 覆盖，模型 fade 子集与门禁放行腿长期跑赢此线；独赢热门水位过高只作辅助）\n")

    def sp_leg(x):
        if x["line_home"] is None or x["cov_adj"] is None:
            return None
        lv = abs(x["line_home"])
        if x["cov_home"] >= x["cov_away"]:      # 让分主胜
            sign = "-" if x["line_home"] < 0 else "+"
            return f'{x["home_cn"]} {sign}{lv}', x["cov_adj"], x.get("num"), "home", x
        sign = "+" if x["line_home"] < 0 else "-"   # 让分客胜：客队为让分方时显示 -
        return f'{x["away_cn"]} {sign}{lv}', x["cov_adj"], x.get("num"), "away", x

    spread_pool = sorted((t for t in (sp_leg(x) for x in rows_analyzed) if t),
                          key=lambda t: -t[1])
    star_combo = None      # 2026-11-10: ⑤节投资收益的今日注单 (本报告⭐串)
    for i, (txt, cov, _n, _s, x) in enumerate(spread_pool[:4]):
        L.append(f'- 腿{i+1}：{txt} 覆盖 ~{cov:.0%}【{leg_tier(x)}】')
    L.append("> 分层：⭐⭐⭐主力=核心盈利腿；大分差⭐=预测分差≥10 的⭐场（实盘 13/13）且覆盖≥58%；"
              "参考=仅展示不建议跟。\n")
    if len(spread_pool) >= 2:
        (ta, ca, na, sa, _xa), (tb, cb, nb, sb, _xb) = spread_pool[0], spread_pool[1]
        # 2026-11-07: 组合赔率用竞彩让分实价 (未开售退回 1.75 假设; EV 同口径)
        oa = _jc_leg_odds(na, sa)
        ob = _jc_leg_odds(nb, sb)
        star_combo = {"legs": f"{ta} + {tb}", "oa": oa, "ob": ob,
                      "est_a": oa == SPREAD_ODDS_ASSUME, "est_b": ob == SPREAD_ODDS_ASSUME}
        ev_sp = ca * cb * oa * ob
        tag_sp = ("今日优化建议" if ev_sp >= EV_LINE_ADMIT else
                  "负期望·仅结构参考" if ev_sp < EV_LINE_BREAK else "未达准入线1.05·仅结构参考")
        est_a, est_b = oa == SPREAD_ODDS_ASSUME, ob == SPREAD_ODDS_ASSUME
        if est_a and est_b:
            odds_note = f'让分赔率按 {SPREAD_ODDS_ASSUME} 保守假设（玩法未开售，开售后以实价为准）'
        else:
            odds_note = '竞彩让分实价 %s%.2f / %s%.2f' % (
                '腿1估算' if est_a else '腿1 ', oa, '腿2估算' if est_b else '腿2 ', ob)
        L.append(f'\n**⭐ 重点让分组合串（{tag_sp}）**：{ta} + {tb} '
                  f'≈ **{oa * ob:.2f} 倍**（{odds_note}），'
                  f'覆盖 ~{ca * cb:.0%}，EV≈{ev_sp:.2f}')
    L.append("")

    L.append("**独赢串**（主力+配料结构：每串至少 1 个⭐⭐⭐主力腿；⭐场仅作配料腿且方向胜率≥75%；"
              "整串 EV≥1.05 才可跟；**⭐独赢单注一律不推**——80% 命中×约 1.30 均价≈保本，结构性负期望；"
              "EV 用校准概率（P 映射 99 场分桶），“命中”仍为模型原口径）\n")
    # 博冷腿: 模型翻向冷门方(🎲)或阵营反转的最大分歧场
    others_all = rows_analyzed
    mkt_flip = [x for x in others_all if (x["p_home"] >= 0.5) != (x["p_fair_home"] >= 0.5)]
    gamble = next((x for x in others_all if x["stars"] == "🎲"), None) or (
        max(mkt_flip, key=lambda x: abs(x["edge"]), default=None))
    # 可靠腿池: 定价一致/看低方向, 排除看高与博冷;
    # 2026-11-07 配料腿准入: ⭐场须方向胜率≥75% (65-75% 档实盘仅 64%, 低于让分保本线)
    reliable = [x for x in pool if x["sig"] in ("neutral", "fade")
                and x["stars"] != "🎲" and leg_odds(x) >= 1.20
                and (x["stars"] != "⭐" or leg_p(x) >= 0.75)]
    main_legs = [x for x in reliable if x["stars"] == "⭐⭐⭐"]
    combos = []
    seen_pairs = set()
    if main_legs:
        # 稳健: 概率最高主力腿 + 概率最高的合格配料/次主力腿
        m_p = max(main_legs, key=leg_p)
        partners_p = [x for x in reliable if x is not m_p]
        if partners_p:
            f_p = max(partners_p, key=leg_p)
            combos.append(("稳健", m_p, f_p))
            seen_pairs.add((m_p["num"], f_p["num"]))
        # 进取: EV 最高主力腿 + EV 最高的合格配料/次主力腿
        m_e = max(main_legs, key=ev_pick)
        partners_e = [x for x in reliable if x is not m_e]
        if partners_e:
            f_e = max(partners_e, key=ev_pick)
            if (m_e["num"], f_e["num"]) not in seen_pairs:
                combos.append(("进取", m_e, f_e))
    elif reliable:
        L.append("- 今日无⭐⭐⭐主力腿：独赢串按规则不出（宁缺毋滥，盈利腿看让分主战场）。\n")
    if gamble is not None:
        g_pool = main_legs or reliable
        if g_pool:
            g = max(g_pool, key=ev_pick)
            if gamble is not g:
                combos.append(("博冷", gamble, g))
    for tag, a, b in combos:
        la, oa_, _ = leg(a)
        lb, ob, _ = leg(b)
        note_bits = []
        for x, l in ((a, la), (b, lb)):
            if x["sig"] == "fade_home":
                note_bits.append("%s为看高方向" % l)
        note = ("（%s，把握打折）" % "、".join(note_bits)) if note_bits else ""
        ev_c = ev_pick(a) * ev_pick(b)
        ev_tag_s = ev_tag(ev_c)
        role_a = "主力" if a["stars"] == "⭐⭐⭐" else "配料"
        role_b = "主力" if b["stars"] == "⭐⭐⭐" else "配料"
        L.append(f'- {tag}：{la}（{role_a}）+ {lb}（{role_b}）= **{oa_ * ob:.2f}**'
                  f'（命中 ~{eff_p(a) * eff_p(b):.0%}，串关EV {ev_c:.2f}{ev_tag_s}）{note}')
    L.append("")

    L.append("> 单场 σ≈14 分；仅供研究参考，不构成投注建议。\n")

    # ---- ④ 进化简报
    if evo_text:
        L.append("## ④ 进化简报（自动统计）\n")
        L.append(evo_text)

    # ---- ⑤ 投资收益追踪 (2026-11-10 用户需求: 简报含投资收益模块)
    L.extend(_invest_md(date_et, star_combo))
    return "\n".join(L)


def _invest_md(date_et, star_combo):
    """⑤ 投资收益追踪: 竞彩⭐串 100 元模拟的每日注单+累计口径。
    数据源=竞彩100元追踪.md (nba_jc_track 幂等生成, 结算走台账=单一事实源);
    今日注单若首跑未入追踪表, 用本报告⭐串补一行待结算; 空仓日如实标注。"""
    ds = date_et.strftime("%m-%d")
    out = ["## ⑤ 投资收益追踪（竞彩⭐串 100 元模拟）\n",
           "> 口径：每日取简报⭐重点让分组合串模拟 100 元下注（竞彩实价，带 * 为未开售估算）；"
           "结算=台账实际分差 vs 让分线，任一腿失败整串失败；空仓日不下注。完整腿明细见 竞彩100元追踪.md。\n"]
    try:
        with open(JT_TRACK_MD, "r", encoding="utf-8") as f:
            txt = f.read()
        # 只取「每日注单」节 (腿明细节同格式行会误入), 无节标题时退回全文
        seg = txt
        if "## 每日注单" in txt and "## 腿明细" in txt:
            seg = txt[txt.index("## 每日注单"):txt.index("## 腿明细")]
        rows = [ln for ln in seg.split("\n") if re.match(r"^\|\s*\d{2}-\d{2}\s*\|", ln)]
        sum_line = next((ln for ln in txt.split("\n") if "累计（仅已结算注单）" in ln), None)
    except Exception:
        return out + ["追踪数据暂不可用（首次运行或文件缺失）。\n"]
    # 今日行: 首跑时追踪表还没有 → 用本报告⭐串补待结算行
    if not any(re.match(r"^\|\s*" + re.escape(ds) + r"\s*\|", ln) for ln in rows):
        if star_combo:
            oa_s = "%.2f%s" % (star_combo["oa"], "*" if star_combo["est_a"] else "")
            ob_s = "%.2f%s" % (star_combo["ob"], "*" if star_combo["est_b"] else "")
            rows.append(f"| {ds} | 本版 | {star_combo['legs']} | {oa_s} | {ob_s} | "
                        f"{star_combo['oa'] * star_combo['ob']:.2f} | 待结算 | — |")
        else:
            rows.append(f"| {ds} | 本版 | —空仓/无推荐 | — | — | — | 空仓 | 0.0 |")
    out.append("| 美东日期 | 版本 | 重点串 | 腿1 | 腿2 | 组合赔率 | 结果 | 当日盈亏 |")
    out.append("|---|---|---|---|---|---|---|---|")
    out.extend(rows)
    out.append("")
    if sum_line:
        out.append(sum_line)
        out.append("")
    return out


# ---------------------------------------------------------------- 网页版简报渲染 (2026-11-10 新增)
# 设计纪律: md 简报是唯一事实源, HTML 只是渲染层 (解析自家固定结构的 md, 不得引入第二套数据口径)
_HTML_CSS = """
:root{--bg:#0f1420;--card:#171f30;--card2:#1c2538;--line:#2a3550;--tx:#dde5f0;--tx2:#8fa0b8;
--orange:#ff8c3a;--gold:#ffc55a;--green:#3ddc84;--red:#ff5c6a;--blue:#5b9dff;--dim:#5a6a85}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--tx);font-family:"Segoe UI",system-ui,-apple-system,"Microsoft YaHei",sans-serif;
line-height:1.65;font-size:15px;padding:24px 14px 60px}
.wrap{max-width:960px;margin:0 auto}
h1{font-size:24px;padding:18px 20px;background:linear-gradient(135deg,#1c2538,#171f30);
border:1px solid var(--line);border-left:4px solid var(--orange);border-radius:12px;margin-bottom:18px}
h1 small{display:block;font-size:12.5px;color:#9db0c9;font-weight:normal;margin-top:6px}
h2{font-size:17px;color:var(--orange);padding:12px 18px 10px;border-bottom:1px solid var(--line);margin-bottom:12px}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:6px 0 14px;margin-bottom:18px;overflow:hidden}
section>blockquote{margin:0 18px 12px;padding:9px 13px;background:#101828;border-radius:8px;
color:var(--tx2);font-size:13px;border-left:3px solid var(--blue)}
table{width:calc(100% - 36px);margin:0 18px 12px;border-collapse:collapse;font-size:13.5px}
th{color:#a8b8cf;font-weight:600;text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);border-right:1px solid #1e2940;
white-space:nowrap;font-size:12.5px}
th:last-child{border-right:none}
td{padding:9px 10px;border-bottom:1px solid #27334e;border-right:1px solid #1e2940;vertical-align:top}
td:last-child{border-right:none}
td.num{text-align:right;font-variant-numeric:tabular-nums}
tr:nth-child(even) td{background:#1a2334}
tr:hover td{background:#22304a}
.c-a{color:var(--blue);font-weight:600}
.c-h{color:var(--orange);font-weight:600}
.st-w{color:var(--green);font-weight:700}
.st-l{color:var(--red);font-weight:700}
.st-p{color:var(--gold);font-weight:600}
.pl-pos{color:var(--green);font-weight:700}
.pl-neg{color:var(--red);font-weight:700}
p{padding:0 18px 10px;color:var(--tx)}
p:last-child{padding-bottom:0}
li{padding:8px 18px 8px 36px;position:relative;list-style:none}
li:before{content:"▪";color:var(--dim);position:absolute;left:18px}
ul{margin:0 0 14px}
strong{color:#fff}
h3{font-size:14.5px;padding:8px 18px 4px;color:var(--tx);font-weight:600}
.s3{color:var(--gold);font-weight:700}
.s2{color:var(--orange);font-weight:600}
.s1{color:var(--dim)}
.ev-g{color:var(--green);font-weight:700}
.ev-o{color:var(--gold);font-weight:600}
.ev-r{color:var(--red);font-weight:700}
.tag{display:inline-block;font-size:11px;padding:1px 8px;border-radius:10px;
background:#22304a;color:var(--blue);margin-left:6px;vertical-align:middle}
.tag-fade{background:#3a2430;color:var(--red)}
.tag-up{background:#1d3a2c;color:var(--green)}
.foot{text-align:center;color:var(--dim);font-size:12px;padding:12px;background:var(--card);
border:1px solid var(--line);border-radius:10px}
.legend{display:flex;gap:14px;flex-wrap:wrap;padding:9px 18px;margin:0 18px 12px;background:#101828;
border-radius:8px;font-size:12px;color:#9db0c9;border:1px solid var(--line)}
.legend .dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:4px;vertical-align:-1px}
.dot-a{background:var(--blue)}.dot-h{background:var(--orange)}.dot-g{background:var(--gold)}.dot-e{background:var(--green)}
@media(max-width:640px){body{padding:12px 6px;font-size:14px}
table{width:calc(100% - 20px);margin:0 10px 10px;font-size:12px}th,td{padding:6px 7px}}
"""


def _html_inline(s):
    """md 行内元素 → HTML: 粗体 / EV 值上色 / 星级徽章 / 信号标签"""
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    # EV 值按达标线上色 (与 nba_gate_core 准入线一致: ≥1.05 绿 / 1.0-1.05 金 / <1.0 红)
    def _ev(m):
        try:
            v = float(m.group(2))
            cls = "ev-g" if v >= EV_LINE_ADMIT else ("ev-o" if v >= EV_LINE_BREAK else "ev-r")
            return f'<span class="{cls}">{m.group(1)}{m.group(2)}</span>'
        except ValueError:
            return m.group(0)
    s = re.sub(r"(EV[≈=]|串关EV )(0\.\d+|1\.\d+)", _ev, s)
    # 星级徽章 (先长后短, 防 ⭐⭐ 抢先匹配)
    s = s.replace("⭐⭐⭐", '<span class="s3">⭐⭐⭐</span>')
    s = s.replace("⭐⭐", '<span class="s2">⭐⭐</span>')
    s = re.sub(r"⭐(?!<)", '<span class="s1">⭐</span>', s)
    # 信号/裁决标签
    s = s.replace("看低信号", '<span class="tag tag-fade">看低信号</span>')
    s = s.replace("看低信号、", '<span class="tag tag-fade">看低信号</span>、').replace("、看低信号", "、<span class=\"tag tag-fade\">看低信号</span>")
    s = s.replace("价值信号", '<span class="tag tag-up">价值信号</span>')
    s = s.replace("🎲", '<span class="tag">🎲博冷</span>')
    # 投资收益模块配色 (2026-11-10): 结果徽章 + 盈亏/ROI 数值分色
    s = s.replace("✅", '<span class="st-w">✅</span>')
    s = s.replace("✗", '<span class="st-l">✗</span>')
    s = s.replace("待结算", '<span class="st-p">待结算</span>')
    s = re.sub(r"(盈亏|ROI)\s*<strong>([+＋\-－]?)([\d.]+)\s*(元|%)\s*</strong>",
               lambda m: '%s <strong class="%s">%s%s%s</strong>' % (
                   m.group(1),
                   "pl-pos" if m.group(2) not in ("-", "－") else "pl-neg",
                   m.group(2) or "+", m.group(3), m.group(4)), s)
    return s


def _duo_color(s):
    """客/主双数据分色: 单元格含 'X% / Y%' 或 'X.XX / X.XX' 模式时, 客=蓝 主=橙。
    队名嵌在数字旁也兼容 (如 '凯尔特人52% / 76人48%')。非双数据单元格返回 None。"""
    m = re.match(r"^(.*?)(\d+(?:\.\d+)?%)(\s*/\s*)(.+?)(\d+(?:\.\d+)?%)(.*)$", s)
    if m:
        return (f'{m.group(1)}<span class="c-a">{m.group(2)}</span>{m.group(3)}'
                f'<span class="c-h">{m.group(4)}{m.group(5)}</span>{m.group(6)}')
    m = re.match(r"^(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)$", s)
    if m:
        return f'<span class="c-a">{m.group(1)}</span> / <span class="c-h">{m.group(2)}</span>'
    return None


def _html_table(rows):
    """md 表格块 → HTML (第 1 行表头, 第 2 行分隔跳过)"""
    out = ["<table>"]
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    if cells:
        out.append("<tr>" + "".join(f"<th>{_html_inline(c)}</th>" for c in cells[0]) + "</tr>")
    for r in cells[2:]:
        tds = []
        for c in r:
            # 数值类单元格 (以数字/%开头) 右对齐 + 表格数字字体; 双数据单元格客主分色;
            # 纯带符号数值 (当日盈亏列) 正绿负红 (2026-11-10 ⑤节)
            cls = ' class="num"' if re.match(r"^[\d+\-±~≈%/[].", c) else ""
            if re.match(r"^[+＋][\d.]+$", c.strip()):
                c = '<span class="pl-pos">%s</span>' % c.strip()
            elif re.match(r"^-[\d.]+$", c.strip()):
                c = '<span class="pl-neg">%s</span>' % c.strip()
            duo = _duo_color(c)
            inner = duo if duo is not None else _html_inline(c)
            tds.append(f"<td{cls}>{inner}</td>")
        out.append("<tr>" + "".join(tds) + "</tr>")
    out.append("</table>")
    return "".join(out)


def md_to_html(md_text):
    """深色数据风网页版简报: 解析自家 md 固定结构 (h1/h2/表格/列表/引用/段落)。
    按二级标题分区块卡片; 数据仍来自 md 单一事实源。"""
    lines = md_text.split("\n")
    body, buf, section_open = [], [], False

    def flush():
        nonlocal buf
        if buf:
            body.append("".join(buf))
            buf.clear()

    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(lines[i])
                i += 1
            buf.append(_html_table(rows))
            continue
        if ln.startswith("## "):
            flush()
            if section_open:
                body.append("</section>")
            body.append(f"<section><h2>{_html_inline(ln[3:])}</h2>")
            section_open = True
        elif ln.startswith("# "):
            flush()
            if section_open:
                body.append("</section>")
                section_open = False
            body.append(f"<h1>{_html_inline(ln[2:])}<small>数据源: 模型+ESPN+500网竞彩 · 网页版仅渲染, 口径以文本版为准</small></h1>"
                        "<div class='legend'>"
                        "<span><span class='dot dot-a'></span>蓝色=客队数据</span>"
                        "<span><span class='dot dot-h'></span>橙色=主队数据</span>"
                        "<span><span class='dot dot-g'></span>⭐星级越高越可靠</span>"
                        "<span><span class='dot dot-e'></span>EV≥1.05 达标可跟</span>"
                        "<span><span class='dot' style='background:var(--red)'></span>红色=负期望勿跟</span>"
                        "</div>")
        elif ln.startswith("> "):
            buf.append(f"<blockquote>{_html_inline(ln[2:])}</blockquote>")
        elif ln.startswith("- "):
            txt = _html_inline(ln[2:])
            hi = ("主力" in ln) or ("EV" in ln and "⚠️" not in ln)
            buf.append(f'<li class="{"hi" if hi else ""}">{txt}</li>')
        elif ln.startswith("**") and ln.rstrip().endswith("**") and "：" in ln:
            buf.append(f"<h3>{_html_inline(ln)}</h3>")
        elif ln.strip():
            buf.append(f"<p>{_html_inline(ln)}</p>")
        i += 1
    flush()
    if section_open:
        body.append("</section>")
    return ("<!DOCTYPE html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>NBA 竞彩预测简报</title><style>" + _HTML_CSS + "</style></head>"
            "<body><div class=\"wrap\">" + "".join(body) +
            "<div class='foot'>预测仅供研究参考，不构成投注建议 · 本页由简报文本自动渲染，口径以文本版为准</div>"
            "</div></body></html>")


# ---------------------------------------------------------------- 进化
def _amer_prob(o):
    """美式赔率 → 原始隐含概率 (两项盘去水前)"""
    try:
        o = float(o)
        return abs(o) / (abs(o) + 100.0) if o < 0 else 100.0 / (o + 100.0)
    except (TypeError, ValueError):
        return None


def nba_clv(picks):
    """CLV 追踪 (2026-10-29 移植自足球长期盈利路线图):
    下注后市场线是否朝下注方向移动。口径分牌型:
    - 胜负: DK 独赢隐含概率涨幅 p_close/p_at - 1 (两项盘归一, 免水位差污染)
    - 让分: DK 让分线朝下注方向移动的分数 (主队注: at-close; 客队注: close-at)
    - 大小分: 总分线移动 (大: close-at; 小: at-close)
    数据源: nba_odds_history.json (14:00 预测快照 + 22:00 临场收盘快照两点)
    为什么用 CLV: 微利场景 ROI 统计上不可验证 (需要数千注), CLV 30-50 注即可
    验证真 edge, 快几十倍 — 是唯一可短期判决的指标"""
    oh = load_json(ODDS_HISTORY, [])
    idx = {}
    EN2CN = {v: k for k, v in CN2EN.items()}   # pick_desc 为中文队名, 台账 home/away 为英文
    for o in oh:
        idx.setdefault((o.get("game_date"), o.get("home"), o.get("away")), []).append(o)
    out = {"spread": [], "total": [], "ml": []}
    for e in picks:
        if not e.get("logged"):
            continue
        snaps = sorted(idx.get((e.get("game_date"), e.get("home"), e.get("away")), []),
                       key=lambda s: s.get("ts", ""))
        before = [s for s in snaps if s.get("ts", "") <= e["logged"]]
        after = [s for s in snaps if s.get("ts", "") > e["logged"]]
        if not before or not after:
            continue
        b, a = before[-1], after[-1]
        desc = e.get("pick_desc") or ""
        pd_ = e.get("pick_dir") or ""
        home, away = e.get("home") or "", e.get("away") or ""
        h_cn, a_cn = EN2CN.get(home, ""), EN2CN.get(away, "")
        home_hit = home and (home in desc or (h_cn and h_cn in desc))
        away_hit = away and (away in desc or (a_cn and a_cn in desc))
        if pd_ == "胜负":
            ph0, ph1 = _amer_prob(b.get("ml_home")), _amer_prob(a.get("ml_home"))
            pa0, pa1 = _amer_prob(b.get("ml_away")), _amer_prob(a.get("ml_away"))
            if not (ph0 and ph1 and pa0 and pa1):
                continue
            s0, s1 = ph0 + pa0, ph1 + pa1
            if home_hit:
                p0, p1 = ph0 / s0, ph1 / s1
            elif away_hit:
                p0, p1 = pa0 / s0, pa1 / s1
            else:
                continue
            out["ml"].append(p1 / p0 - 1.0)
        elif pd_ == "让分":
            try:
                b_sp, a_sp = float(b.get("spread")), float(a.get("spread"))
            except (TypeError, ValueError):
                continue
            if home_hit:
                out["spread"].append(b_sp - a_sp)   # 主队注: 线变深(更负)=市场朝我们移动
            elif away_hit:
                out["spread"].append(a_sp - b_sp)
        elif pd_ == "大小分":
            try:
                b_t, a_t = float(b.get("total")), float(a.get("total"))
            except (TypeError, ValueError):
                continue
            if "大" in desc:
                out["total"].append(a_t - b_t)
            elif "小" in desc:
                out["total"].append(b_t - a_t)
    return out


def nba_clv_shadow(ledger):
    """影子 CLV (2026-11-10 新增, 用户批准的加速验证项):
    对全部有星级的场按"模型方向"算 CLV, 不要求实际跟注——门禁空仓日多, 实盘 CLV 积累慢,
    影子腿用同一赔率快照对, 让 edge 验证样本几周内翻几倍。
    方向推导: 独赢腿 = 模型 p_home 站谁; 让分腿 = 模型 margin 相对市场线的覆盖方向
    (margin > -mkt_spread = 主队覆盖注, else 客队覆盖注)。pick 场也在内, 与实盘 CLV 分开统计。
    无 logged/无星级/无快照的场自动跳过。"""
    oh = load_json(ODDS_HISTORY, [])
    idx = {}
    for o in oh:
        idx.setdefault((o.get("game_date"), o.get("home"), o.get("away")), []).append(o)
    out = {"spread": [], "ml": []}
    for e in ledger:
        if not e.get("logged") or e.get("stars") is None:
            continue
        snaps = sorted(idx.get((e.get("game_date"), e.get("home"), e.get("away")), []),
                       key=lambda s: s.get("ts", ""))
        before = [s for s in snaps if s.get("ts", "") <= e["logged"]]
        after = [s for s in snaps if s.get("ts", "") > e["logged"]]
        if not before or not after:
            continue
        b, a = before[-1], after[-1]
        # 独赢影子腿: 模型胜率方向 (DK 独赢去水概率比, 与实盘口径一致)
        p = e.get("p_home")
        if p is not None:
            ph0, ph1 = _amer_prob(b.get("ml_home")), _amer_prob(a.get("ml_home"))
            pa0, pa1 = _amer_prob(b.get("ml_away")), _amer_prob(a.get("ml_away"))
            if ph0 and ph1 and pa0 and pa1:
                s0, s1 = ph0 + pa0, ph1 + pa1
                if p >= 50:
                    out["ml"].append((ph1 / s1) / (ph0 / s0) - 1.0)
                else:
                    out["ml"].append((pa1 / s1) / (pa0 / s0) - 1.0)
        # 让分影子腿: 模型 margin 相对市场线的覆盖方向 (mkt_spread=主队线, mkt_margin=-mkt_spread)
        m, ms = e.get("margin"), e.get("mkt_spread")
        if m is not None and ms is not None:
            try:
                b_sp, a_sp = float(b.get("spread")), float(a.get("spread"))
            except (TypeError, ValueError):
                continue
            if m > -ms:
                out["spread"].append(b_sp - a_sp)   # 主队覆盖注: 线变深=朝我们移动
            else:
                out["spread"].append(a_sp - b_sp)
    return out


def wilson_ci(hits, n, z=1.96):
    """Wilson 95% CI for binomial proportion. Returns (low, high) or (None, None).
    研究严谨性接入 (2026-12-04): 每个命中率附置信区间, 避免裸数字误导。
    """
    if n <= 0:
        return None, None
    p = hits / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def block_bootstrap_ci(dates, outcomes, block_days=7, reps=1000, seed=42):
    """日期 block bootstrap 95% CI (可复现, seed 固定).
    同日比赛保持在一起, 块按连续日历天划分, 循环抽样。
    用于 fade 滑窗等时间序列指标, 捕捉自相关导致的低估不确定性。
    """
    if not outcomes:
        return None, None
    dates = list(dates)
    outcomes = list(outcomes)
    unique_days = sorted(set(dates))
    by_day = {d: [outcomes[i] for i, dd in enumerate(dates) if dd == d] for d in unique_days}
    start = _date.fromisoformat(unique_days[0])
    end = _date.fromisoformat(unique_days[-1])
    blocks = []
    for off in range(0, (end - start).days + 1, block_days):
        days = [by_day[d] for d in unique_days
                if start + timedelta(days=off) <= _date.fromisoformat(d)
                < start + timedelta(days=off + block_days)]
        if days:
            blocks.append([x for d in days for x in d])
    if not blocks:
        return None, None
    import random
    rng = random.Random(seed)
    draws = []
    n = len(outcomes)
    for _ in range(reps):
        pool = []
        sampled = 0
        while sampled < n:
            idx = rng.randint(0, len(blocks) - 1)
            pool.extend(blocks[idx])
            sampled += len(blocks[idx])
        draws.append(sum(pool[:n]) / n)
    draws.sort()
    return draws[int(0.025 * reps)], draws[int(0.975 * reps)]


def evolve(ledger, rows):
    """校准 + 信号滚动统计；返回 (变更说明, md文本)，并写 EVO 文件"""
    evo = load_json(EVO, {"daily": [], "changes": []})
    scored = [r for r in ledger if r.get("scored")]
    total = len(scored)
    hits = sum(1 for r in scored if r.get("hit"))
    picks = [r for r in scored if r.get("pick")]
    pick_hit = sum(1 for r in picks if r.get("hit"))
    errs = [abs(r.get("err", 0)) for r in scored if r.get("err") is not None]
    avg_err = sum(errs) / len(errs) if errs else 0

    # HF 校准：σ 实际值 + 覆盖概率分桶
    margins_err, buckets = [], defaultdict(lambda: [0, 0])
    for r in rows:
        try:
            line = float(r["close_spread_home"])
            am = float(r["ats_margin"])
            margins_err.append(am)
            cp = float(r["close_home_cover_prob"])
            b = min(3, max(0, int((cp - 0.3) / 0.1)))
            buckets[b][1] += 1
            if (am > 0) == (cp >= 0.5):
                buckets[b][0] += 1
        except (KeyError, ValueError):
            continue
    n_err = len(margins_err)
    mean_err = sum(margins_err) / n_err if n_err else 0
    std_err = math.sqrt(sum((e - mean_err) ** 2 for e in margins_err) / (n_err - 1)) if n_err > 1 else SIGMA_DEFAULT
    sigma_now = evo.get("sigma_effective", SIGMA_DEFAULT)
    change_note = ""
    if n_err >= 40 and abs(std_err - sigma_now) > 1.2 and 12.0 <= std_err <= 16.0:
        evo["sigma_effective"] = round(std_err, 1)
        evo["changes"].append({"date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                               "what": f"σ {sigma_now} -> {std_err:.1f}",
                               "reason": f"{n_err} 场让分残差校准"})
        change_note = f"⚠️ σ 已按 {n_err} 场校准由 {sigma_now} 调整为 {std_err:.1f}"

    evo["stats"] = {"asof": datetime.now().strftime("%Y-%m-%d %H:%M"), "scored": total,
                    "hit": hits, "rate": round(hits / total, 3) if total else None,
                    "pick_scored": len(picks), "pick_hit": pick_hit,
                    "pick_rate": round(pick_hit / len(picks), 3) if picks else None,
                    "avg_err": round(avg_err, 1), "hf_std": round(std_err, 2), "hf_n": n_err,
                    "buckets": {f"{0.3 + k * 0.1:.0%}-{0.3 + (k + 1) * 0.1:.0%}":
                                f"{v[0]}/{v[1]}" for k, v in sorted(buckets.items())}}
    # ── 每日日记录 (2026-12-06 修复1: 进化闭环三件套——daily 数组从未被写入, 导致进化日志空转)
    # 每次运行追加一条快照 (同日重复运行则覆盖当日条目), 供简报"进化状态"板块与里程碑回溯
    _today_key = datetime.now().strftime("%Y-%m-%d")
    _daily_entry = {"ts": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    "date": _today_key,
                    "scored": total, "hit": hits,
                    "rate": round(hits / total, 3) if total else None,
                    "pick_scored": len(picks), "pick_hit": pick_hit,
                    "avg_err": round(avg_err, 1)}
    if not isinstance(evo.get("daily"), list):
        evo["daily"] = []
    evo["daily"] = [x for x in evo["daily"]
                    if not (isinstance(x, dict) and x.get("date") == _today_key)]
    evo["daily"].append(_daily_entry)
    evo["daily"] = evo["daily"][-400:]
    # 里程碑阶段判定 (2026-10-29 盈利导向): 100/200/400/1000 场到点自动输出一次
    # 带宽=1.96*sqrt(p(1-p)/n); 三线并看: 整体命中 + ⭐推荐 + fade 子集
    MILESTONES = {100: "粗判 ±9.5pp", 200: "区间雏形 ±6.7pp",
                  400: "真正稳定 ±4.8pp", 1000: "全季终判 ±3.0pp"}
    evo.setdefault("milestones", {})
    ms_md = []

    # ---- 参数冻结令 (2026-10-29 立令, 用户同意): 模型参数锁死; 原定至 2026-11-09 (100 场)
    # 根因: 43 场 walk-forward 既是调参集又是验证集 (样本内证据), 唯一干净检验是实盘台账;
    # 冻结期间只允许 ①bug 修复(留档) ②伤病分档的数据驱动校准 (校准器攒样本自动学)
    # 2026-11-09 解冻日分析建议 E (用户确认): 到期日已到但 100 场未达成 → 实质延续至满 100 场
    # 2026-11-10 用户指令解封: "14 点的任务完成后解封" — 全流程跑毕(结算至 98 场, 308 进行中留 14:00 结算)
    #   自本日起解除冻结纪律; 参数校准通道开启, 但任何参数变更仍须用户确认后才动 (纪律不变)
    FREEZE_OFF = "2026-11-10"      # 解封日: 用户指令 (原定 2026-11-09 满百解冻, 实际 98 场时提前解封)
    freeze_active = (datetime.now().strftime("%Y-%m-%d") < FREEZE_OFF)
    if freeze_active:
        evo["freeze"] = {"until": "满 100 场（2026-11-09 用户确认建议 E 延续）",
                         "since": "2026-10-29",
                         "scope": "σ/λ/HCA/状态层系数/信号系数/SD_TOTAL 全部锁死",
                         "allowed": ["bug修复(留档)", "伤病分档数据驱动校准"]}
        ms_md.append(f'- 🔒 **参数冻结令生效中（实质延续至满 100 场，2026-11-09 用户确认建议 E；当前已结算 {total} 场）**：'
                     '当前所有回测数字（fade 76%、门禁 +49% 等）均属样本内证据，'
                     '**不得用于任何下注规模决策**；期间模型参数只允许 bug 修复与伤病分档校准。')
    else:
        evo["freeze"] = {"until": "2026-11-09(原定满百)", "unfrozen": FREEZE_OFF,
                         "since": "2026-10-29",
                         "status": "已解封（用户指令，解封时已结算 %d 场）" % total,
                         "scope": "σ/λ/HCA/状态层系数/信号系数/SD_TOTAL 校准通道开启",
                         "note": "任何参数变更仍须用户确认后才动；满 100 场时 MILESTONES 自动三线判定"}
        ms_md.append(f'- 🔓 **参数冻结令已解除（2026-11-10 用户指令「14 点的任务完成后解封」；解封时已结算 {total} 场）**：'
                     '参数校准通道开启——σ/P 实盘置信度分桶、伤病分档校准、星级系数与信号桶耦合重构均进入可执行状态；'
                     '**任何参数变更仍须用户确认后才动**（纪律不变）；满 100 场时 MILESTONES 自动输出三线判定。')

    for m, label in sorted(MILESTONES.items()):
        if total >= m and str(m) not in evo["milestones"]:
            rate = hits / total
            band = 1.96 * math.sqrt(max(rate, 0.05) * (1 - rate) / total)
            hi = {100: 0.65, 200: 0.63, 400: 0.62, 1000: 0.60}[m]
            if rate >= hi:
                verdict = "实盘优势成立，按盈利导向正常输出推荐"
            elif rate >= 0.55:
                verdict = "与市场基线无法区分，继续积累、勿加仓"
            else:
                verdict = "回测红利未兑现，收缩下注、只保留选择性子集"
            extras = ""
            if picks:
                extras += f"，⭐推荐 {pick_hit}/{len(picks)}（{pick_hit / len(picks):.0%}）"
            fades = [r for r in scored if r.get("sig") == "fade"]
            if len(fades) >= 5:
                fh = sum(1 for r in fades if r.get("hit"))
                extras += f"，fade子集 {fh}/{len(fades)}（{fh / len(fades):.0%}）"
            # 建议 F (2026-11-09 用户确认): 100 场判定单列 ⭐⭐ 档 (该档此前 8/18=44% 偏低)
            if m == 100:
                _s2 = [r for r in scored if r.get("stars") == "⭐⭐"]
                if _s2:
                    h2 = sum(1 for r in _s2 if r.get("hit"))
                    extras += f"，⭐⭐档 {h2}/{len(_s2)}（{h2 / len(_s2):.0%}，建议 F 单列校准分析）"
            # 建议 F (2026-11-09 用户确认): 100 场判定单列 ⭐⭐ 档 (该档此前 8/18=44% 偏低)
            if m == 100:
                _s2 = [r for r in scored if r.get("stars") == "⭐⭐"]
                if _s2:
                    h2 = sum(1 for r in _s2 if r.get("hit"))
                    extras += f"，⭐⭐档 {h2}/{len(_s2)}（{h2 / len(_s2):.0%}，建议 F 单列校准分析）"
            ms_md.append(f'- 🏁 里程碑 {m} 场（{label}）：整体 {hits}/{total}（{rate:.0%}，'
                         f'Wilson 95% CI [{wilson_ci(hits, total)[0]:.1%}–{wilson_ci(hits, total)[1]:.1%}]，'
                         f'带宽 ±{band * 100:.0f}pp{extras}）→ {verdict}')
            evo["milestones"][str(m)] = {"date": datetime.now().strftime("%Y-%m-%d"),
                                         "total": total, "hit": hits,
                                         "rate": round(rate, 3), "verdict": verdict}
    md = []
    # 实盘置信度分桶 (2026-11-04 增: 仅展示/积累, 解冻后按此决定是否校准 σ 与 P 映射; 不改参数)
    live_b = defaultdict(lambda: [0, 0])
    for r in scored:
        p = r.get("p_home")
        if p is None:
            continue
        try:
            b = min(4, max(0, int((p / 100.0 - 0.5) / 0.1)))
        except TypeError:
            continue
        live_b[b][1] += 1
        if r.get("hit"):
            live_b[b][0] += 1
    evo["live_buckets"] = {f"{0.5 + k * 0.1:.0%}-{0.6 + k * 0.1:.0%}": f"{v[0]}/{v[1]}"
                           for k, v in sorted(live_b.items()) if v[1] > 0}
    md.append(f'- 台账实盘：{total} 场 {hits} 命中（{hits / total:.0%}）'
              + (f'，Wilson 95% CI [{wilson_ci(hits, total)[0]:.1%}–{wilson_ci(hits, total)[1]:.1%}]' if total else ''))
    if picks:
        _wl, _wh = wilson_ci(pick_hit, len(picks))
        md.append(f'- ⭐推荐单独统计：{pick_hit}/{len(picks)}（{pick_hit / len(picks):.0%}）'
                  + (f'，Wilson 95% CI [{_wl:.1%}–{_wh:.1%}]' if len(picks) >= 5 else ''))
    md.append(f'- 平均分差误差：{avg_err:.1f} 分')
    # 星级命中率分桶 (赛后闭环: 星级阈值校准的数据来源, n≥20/桶 才有参考意义)
    star_b = defaultdict(lambda: [0, 0])
    for r in scored:
        if r.get("stars"):
            star_b[r["stars"]][1] += 1
            if r.get("hit"):
                star_b[r["stars"]][0] += 1
    if star_b:
        parts = []
        for k in ["⭐⭐⭐", "⭐⭐", "⭐", "🎲"]:
            if k in star_b:
                h, n = star_b[k]
                parts.append(f"{k}:{h}/{n}（{h / n:.0%}）" if n else f"{k}:0/0")
        md.append('- 星级命中分布（校准星级阈值的依据）：' + "，".join(parts))
    # 信号兑现率滑窗监控 (2026-11-09 解冻日分析建议 B, 用户确认): fade 30 场滑窗 <55% 再议降权
    # 口径与 nba_predict.settle_pick_direction 让分结算一致: 主队覆盖 = actual_margin > -mkt_spread
    # (台账 mkt_spread=主队视角让分线, 负=主队让; push 恰平线保守计不兑现)
    def _sig_rows(sname):
        rs = [r for r in scored if r.get("sig") == sname
              and r.get("mkt_spread") is not None and r.get("actual_margin") is not None]
        rs.sort(key=lambda r: (r.get("game_date") or "", r.get("away") or "", r.get("home") or ""))
        return rs

    def _sig_hit(r):
        line_margin = -float(r["mkt_spread"])
        if r["actual_margin"] == line_margin:
            return False  # push 恰平线: fade/看高两方向同口径保守计不兑现
        cover_home = r["actual_margin"] > line_margin
        return (not cover_home) if r["sig"] == "fade" else cover_home

    _mon, _fs_n, _fs_h = {}, 0, 0
    for sname in ("fade", "fade_home"):
        rs = _sig_rows(sname)
        if rs:
            h = sum(1 for r in rs if _sig_hit(r))
            if sname == "fade":
                _fs_n, _fs_h = len(rs), h
            _mon[sname] = {"n": len(rs), "hit": h,
                           "rate": round(h / len(rs), 3)}
    if _fs_n:
        _parts = [f"看低 fade {_fs_h}/{_fs_n}（{_fs_h / _fs_n:.0%}）"]
        _fh = _mon.get("fade_home")
        if _fh:
            _parts.append(f"看高 {_fh['hit']}/{_fh['n']}（{_fh['rate']:.0%}）")
        md.append('- 信号兑现率监控（覆盖口径=主队覆盖 actual_margin>-mkt_spread，与让分结算同口径，'
                  '恰平线计不兑现）：' + "，".join(_parts))
        _win = _sig_rows("fade")[-30:]
        _wn = len(_win)
        _wh = sum(1 for r in _win if _sig_hit(r))
        _wr = _wh / _wn if _wn else 0.0
        _trigger = _wn >= 30 and _wr < 0.55
        _tail = (" ⚠️ <55% 触发预设条件：再议降权（须用户确认，冻结令期间不动系数）" if _trigger
                 else "（≥55%，未触发）" if _wn >= 30 else f"（滑窗 {_wn}/30 未满，未触发）")
        _ci_txt = ""
        if _wn >= 10:
            _bd = [r.get("game_date", "") for r in _win]
            _bo = [1 if _sig_hit(r) else 0 for r in _win]
            _bl, _bh = block_bootstrap_ci(_bd, _bo)
            _ci_txt = f"，block bootstrap 95% CI [{_bl:.1%}–{_bh:.1%}]"
        md.append(f"- fade 30 场滑窗（建议 B）：{_wh}/{_wn}（{_wr:.0%}）" + _ci_txt + _tail)
        evo["fade_monitor"] = {"asof": datetime.now().strftime("%Y-%m-%d %H:%M"),
                               "fade": _mon["fade"], "fade_home": _mon.get("fade_home"),
                               "window_n": _wn, "window_hit": _wh,
                               "window_rate": round(_wr, 3), "trigger": _trigger}
        # 每 10 场 fade 留档一次快照 (建议 B 的复盘节奏; 按 mile 幂等, 不随每日重跑重复追加)
        _hist = evo.setdefault("fade_monitor_history", [])
        _mile = (_fs_n // 10) * 10
        if _mile >= 10 and not any(h.get("mile") == _mile for h in _hist):
            _hist.append({"date": datetime.now().strftime("%Y-%m-%d"), "mile": _mile,
                          "fade_n": _fs_n, "cum": f"{_fs_h}/{_fs_n}", "window": f"{_wh}/{_wn}"})
    # CLV 追踪 (2026-10-29 移植自足球长期盈利路线图): 下注后市场朝下注方向移动幅度
    # 正 = 市场最终同意我们的判断 = 真实 edge 的最快捷证指标 (30-50 注即可判定, 比 ROI 快几十倍)
    all_picks = [r for r in ledger if r.get("pick")]
    clv = nba_clv(all_picks) if all_picks else None
    clv_snap = None
    if clv:
        parts = []
        n_tot = sum(len(v) for v in clv.values())
        if clv["spread"]:
            avg = sum(clv["spread"]) / len(clv["spread"])
            pos = sum(1 for c in clv["spread"] if c > 0)
            parts.append(f"让分线移 {avg:+.2f} 分（n={len(clv['spread'])}, 正向 {pos}/{len(clv['spread'])}）")
        if clv["total"]:
            avg = sum(clv["total"]) / len(clv["total"])
            parts.append(f"总分线移 {avg:+.2f} 分（n={len(clv['total'])}）")
        if clv["ml"]:
            avg = sum(clv["ml"]) / len(clv["ml"])
            parts.append(f"独赢概率移 {avg * 100:+.1f}%（n={len(clv['ml'])}）")
        if parts:
            md.append('- CLV 追踪（下注后市场朝下注方向移动；正=有真实 edge 迹象）：' + "，".join(parts))
            clv_snap = {"n": n_tot,
                        "spread_avg": round(sum(clv["spread"]) / len(clv["spread"]), 3) if clv["spread"] else None,
                        "total_avg": round(sum(clv["total"]) / len(clv["total"]), 3) if clv["total"] else None,
                        "ml_avg": round(sum(clv["ml"]) / len(clv["ml"]), 4) if clv["ml"] else None}
            if n_tot >= 30:
                sp_avg = clv_snap["spread_avg"] or 0
                ml_avg = clv_snap["ml_avg"] or 0
                if sp_avg > 0.5 or ml_avg > 0.01:
                    md.append('  ✅ CLV 显著为正（让分>0.5分或独赢>1%）→ 存在真实 edge 迹象，ROI 为负也只是方差未收敛')
                elif sp_avg > 0 or ml_avg > 0:
                    md.append('  ➖ CLV 弱正 → 有轻微 edge 迹象，继续积累')
                else:
                    md.append('  ⚠️ CLV 非正 → 无真实 edge 迹象；若实盘亦亏应收缩下注，降级研究工具')
        if clv_snap:
            evo["clv"] = clv_snap
    # 影子 CLV (2026-11-10 新增): 全部⭐场按模型方向算, 含未跟注腿, 加速 edge 验证
    try:
        sh = nba_clv_shadow(ledger)
    except Exception:
        sh = None
    if sh:
        sh_parts = []
        if sh["spread"]:
            sh_parts.append(f"让分线移 {sum(sh['spread']) / len(sh['spread']):+.2f} 分（n={len(sh['spread'])}, 正向 {sum(1 for c in sh['spread'] if c > 0)}/{len(sh['spread'])}）")
        if sh["ml"]:
            sh_parts.append(f"独赢概率移 {sum(sh['ml']) / len(sh['ml']) * 100:+.1f}%（n={len(sh['ml'])}）")
        if sh_parts:
            md.append('- 影子 CLV（全部⭐场按模型方向，含未跟注腿；n≥30 同样给三档判定）：' + "，".join(sh_parts))
            evo["clv_shadow"] = {"spread_avg": round(sum(sh["spread"]) / len(sh["spread"]), 3) if sh["spread"] else None,
                                 "ml_avg": round(sum(sh["ml"]) / len(sh["ml"]), 4) if sh["ml"] else None,
                                 "n": sum(len(v) for v in sh.values())}
            # 影子判定 (与实盘同门槛): 让分>0.5分或独赢>1%
            _sp = evo["clv_shadow"]["spread_avg"]
            _ml = evo["clv_shadow"]["ml_avg"]
            _sn = evo["clv_shadow"]["n"]
            if _sn >= 30:
                if (_sp or 0) > 0.5 or (_ml or 0) > 0.01:
                    md.append('  ✅ 影子 CLV 显著为正 → 模型方向存在真实 edge 迹象（含未跟注腿）')
                elif (_sp or 0) > 0 or (_ml or 0) > 0:
                    md.append('  ➖ 影子 CLV 弱正 → 有轻微 edge 迹象，继续积累')
                else:
                    md.append('  ⚠️ 影子 CLV 非正 → 模型方向无 edge 迹象，收缩下注范围')
    # BPI 对照分桶 (2026-11-10 新增): 模型与 ESPN BPI 同向/相左时各自实际命中
    # bpi_home 由简报生成时写回台账 (11-10 起积累, 历史场无此数据); n≥50 后裁决 BPI 升级或保持对照
    bp = [r for r in scored if r.get("bpi_home") is not None and r.get("actual_margin") is not None]
    if len(bp) >= 5:
        agree = [r for r in bp if (r["bpi_home"] >= 50) == (r["p_home"] >= 50)]
        disagree = [r for r in bp if (r["bpi_home"] >= 50) != (r["p_home"] >= 50)]
        _bh = lambda rs: sum(1 for r in rs if (r["bpi_home"] >= 50) == (r["actual_margin"] > 0))
        _mh = lambda rs: sum(1 for r in rs if r.get("hit"))
        md.append(f'- BPI 对照分桶（11-10 起积累）：模型与 BPI 同向 {len(agree)} 场（模型命中 {_mh(agree)}/{len(agree)}），'
                  f'相左 {len(disagree)} 场（模型对 {_mh(disagree)}/{len(disagree)}、BPI 对 {_bh(disagree)}/{len(disagree)}）')
        evo["bpi_buckets"] = {"n": len(bp), "agree": len(agree), "disagree": len(disagree)}
    save_json(EVO, evo)
    md.append(f'- HF 样本校准（n={n_err}）：让分残差 σ 实际 {std_err:.2f}（模型当前 {sigma_now}）'
              + ("——在容差内，不调整" if not change_note else ""))
    if evo["stats"].get("buckets"):
        md.append(f'- 覆盖概率分桶（预测→实际）：'
                  + "，".join(f"{k}:{v}" for k, v in evo["stats"]["buckets"].items()))
    lb = evo.get("live_buckets")
    if lb:
        md.append(f'- 实盘置信度分桶（预测→实际，解冻校准依据）：'
                  + "，".join(f"{k}:{v}" for k, v in lb.items())
                  + (f"（n≥{LIVE_CAL_N} 后解冻再判 σ/P）" if total >= LIVE_CAL_N
                     else f"（样本不足 {total}/{LIVE_CAL_N}，仅积累）"))
    if ms_md:
        md.extend(ms_md)
    if change_note:
        md.append(f'- {change_note}')
    return change_note, "\n".join(md)


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="美东比赛日 YYYY-MM-DD（默认美东今天）")
    ap.add_argument("--injury", default="", help='"队名:分值,..." 正值=削弱')
    ap.add_argument("--predict", action="store_true", help="调 nba_predict.py --pick 入账后出简报")
    ap.add_argument("--report", action="store_true", help="仅生成简报（不重复入账）")
    ap.add_argument("--evolve", action="store_true", help="仅跑进化分析")
    ap.add_argument("--backtest", action="store_true", help="周期性严谨回测: Wilson CI + block bootstrap + 模型vs市场对比")
    ap.add_argument("--snap", action="store_true", help="仅归档今日+明日 DK 赔率快照 (22:00 临场收盘线, CLV 数据源)")
    ap.add_argument("--bpi", action="store_true", help="仅抓取/查看 ESPN BPI 对照胜率（1 小时缓存）")
    a = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8", errors="replace") if hasattr(sys.stdout, "reconfigure") else None

    if a.date:
        date_et = datetime.strptime(a.date, "%Y-%m-%d").date()
    else:
        date_et = datetime.now(ET).date()

    # --- 模式 0：临场赔率快照 (22:00 定时任务; 美东上午≈收盘线, 与 14:00 快照构成 CLV 两时点)
    if a.snap:
        n = 0
        for d in (date_et, date_et + timedelta(days=1)):
            try:
                res = fetch_espn_odds_full(d, archive=True)
                n += len(res)
            except Exception:
                pass
        print(f"[snap] 临场赔率快照已归档: +{n} 条 → nba_odds_history.json (CLV 数据源)")
        # 挂盘检测 + 门禁自动复跑 (2026-11-10 新增): 竞彩让分挂盘后用实价复核门禁裁决,
        # 结果写 nba_gate_rerun.json; 18:00/22:00/06:30 三个快照任务都会执行 (幂等无害)
        _jc_n = -1
        _jc_date = ""
        try:
            _jc = fetch_jingcai()
            _jc_date = (date_et + timedelta(days=1)).strftime("%Y-%m-%d")
            _today_jc = [g for g in _jc if g.get("date") == _jc_date]
            _jc_n = sum(1 for g in _today_jc if g.get("rangfen") is not None)
            print(f"[snap] 竞彩挂盘检测: 北京 {_jc_date} 共 {len(_today_jc)} 场, 让分已挂 {_jc_n} 场")
        except Exception as _e:
            print(f"[snap] 挂盘检测失败: {_e}")
        if _jc_n > 0:
            try:
                import subprocess as _sp
                _r = _sp.run([sys.executable, os.path.join(BASE, "nba_value_gate.py")],
                             capture_output=True, text=True, timeout=300,
                             encoding="utf-8", errors="replace")
                _txt = _r.stdout or ""
                _k = _txt.find("最终裁决")
                _verdict = _txt[max(0, _k - 2):].strip()[:1500] if _k >= 0 else _txt[-600:]
                _log = load_json(GATE_RERUN_LOG, [])
                _log.append({"ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                             "jc_date": _jc_date, "spread_games": _jc_n,
                             "verdict": _verdict})
                save_json(GATE_RERUN_LOG, _log[-200:])
                print(f"[snap] 门禁实价复跑完成 (让分挂盘 {_jc_n} 场) → nba_gate_rerun.json")
            except Exception as _e:
                print(f"[snap] 门禁复跑失败: {_e}")
        return

    # --- 模式 0b：ESPN BPI 对照查询 (只读+缓存, 手动核对用)
    if a.bpi:
        day = fetch_espn_bpi(date_et)
        if not day:
            print(f"[bpi] no ESPN BPI data for {date_et}")
            return
        print(f"ESPN BPI 对照 · 美东 {date_et}（Matchup Predictor 单场胜率）")
        for k, v in sorted(day.items(), key=lambda t: -t[1]["away"]):
            a_, h_ = k.split("||")
            print(f'  {a_} @ {h_}: 客 {v["away"]:.1f}% / 主 {v["home"]:.1f}%  ({v["ts"][:16]}Z)')
        return

    # --- 模式 1：对账+进化（默认，无 --predict/--report/--evolve/--backtest 时）
    if not (a.predict or a.report or a.evolve or a.backtest):
        rc, out = run_predict(["--score"])
        print(f"[score] rc={rc}")
        rows = load_csv_rows()
        ledger = load_json(LEDGER, [])
        note, evo_md = evolve(ledger, rows)
        print(note or "[evolve] updated")
        print(evo_md)
        return

    # --- 模式 2：仅进化
    if a.evolve:
        rows = load_csv_rows()
        note, evo_md = evolve(load_json(LEDGER, []), rows)
        print(note or "[evolve] updated")
        print(evo_md)
        return

    # --- 模式 2b：周期性严谨回测 (v2: 显式区分 ML / ⭐方向 / ATS / 市场基准)
    if a.backtest:
        from nba_eval import evaluate_ledger, render_md, load_hf_map
        led = load_json(LEDGER, [])
        if not any(r.get("scored") for r in led):
            print("[backtest] no scored games in ledger")
            return
        res = evaluate_ledger(led, load_hf_map())
        report = render_md(res, title="NBA 回测报告 v2 (ML / ⭐方向 / ATS / 市场基准)")
        print(report)
        bt_path = os.path.join(BASE, "nba_backtest_report.md")
        with open(bt_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(report + "\n")
        print(f"\n[backtest] report saved → {bt_path}")
        return

    # --- 简报模式（--predict / --report）
    # 阿里云数据源（自建 FC 函数：抓竞彩官方挂盘→games 明细）
    _aliyun_games = []
    try:
        from nba_aliyun_data import fetch_aliyun_odds as _fao
        _ao = _fao(date_et.strftime("%Y-%m-%d"))
        if isinstance(_ao, list):
            _aliyun_games = [g for g in _ao if isinstance(g, dict)]
        elif isinstance(_ao, dict):
            _aliyun_games = [g for g in (_ao.get("games") or []) if isinstance(g, dict)]
        print(f"[aliyun] 数据: {len(_aliyun_games)} 场竞彩明细"
              + (f"（前3: {', '.join(g.get('home_cn','?') + ' vs ' + g.get('away_cn','?') for g in _aliyun_games[:3])}）" if _aliyun_games else ""))
    except Exception as _e:
        print(f"[aliyun] 拉取失败(不阻塞): {_e}")

    # 三源赔率比对（竞彩 vs DK vs 预测市场 → 竞彩贵贱判定，进邮件 HTML 比对板块）
    try:
        from nba_odds_compare import compare_odds as _cmp
        _c = _cmp(date_et.strftime("%Y-%m-%d"))
        print(f"[compare] 赔率比对: {len(_c.get('games', []))} 场 "
              f"(便宜 {sum(1 for g in _c.get('games', []) if g.get('verdict') == 'cheap')} / "
              f"贵 {sum(1 for g in _c.get('games', []) if g.get('verdict') == 'expensive')})")
    except Exception as _e:
        print(f"[compare] 赔率比对失败(不阻塞): {_e}")

    ledger = load_json(LEDGER, [])
    # 预测"明天北京时间"的比赛 = 今天美东（美东比北京慢13小时，今天美东=明天北京）
    # 不加 +1 天：date_et 就是明天北京时间的比赛日
    predict_date = date_et
    day = match_ledger(ledger, predict_date)
    if a.predict:
        if day:
            print(f"[pick] already logged for {predict_date}, skip pick")
        else:
            # 场次来源：ESPN 记分板（免费无 key）
            sched = fetch_espn_odds(predict_date)
            if not sched:
                # 明天没赛程→往后找（最多 3 天）
                for delta in (2, 3, 4):
                    sched = fetch_espn_odds(predict_date + timedelta(days=delta - 1))
                    if sched:
                        predict_date = predict_date + timedelta(days=delta - 1)
                        print(f"[pick] no games tomorrow, found {delta}d ahead: {predict_date}")
                        break
            if not sched:
                print(f"[pick] no ESPN schedule for {predict_date} or next 3 days; abort")
                return
            try:
                fetch_espn_odds_full(predict_date, archive=True)
            except Exception:
                pass
            args = ["--pick"] + [f'{g["away_en"]} @ {g["home_en"]}' for g in sched]
            args += ["--date", predict_date.strftime("%Y-%m-%d"), "--log"]
            if a.injury:
                args += ["--injury", a.injury]
            rc, out = run_predict(args)
            print(f"[pick] rc={rc} games={len(sched)}")
            if rc != 0:
                print(out[-1500:])
                return
    # ── 门禁前置 (2026-12-06 任务②: 简报①板块"门禁裁决"要有当日真实数据) ──
    # predict 入账后立即跑价值门禁, 结果写 nba_value_gate_log.json, 简报板块读取它;
    # 此前门禁从未部署上云(日志停在 11-11), 板块长期显示"无记录"
    # 写 predict_date 供 yml HTML 步骤使用（今天没赛程时 predict_date=明天）
    try:
        with open(os.path.join(BASE, "predict_date.txt"), "w") as _f:
            _f.write(predict_date.strftime("%Y-%m-%d"))
    except Exception:
        pass
    try:
        import subprocess as _sp
        _gate_args = [sys.executable, os.path.join(BASE, "nba_value_gate.py"),
                      "--date", predict_date.strftime("%Y-%m-%d")]
        _gp = _sp.run(_gate_args, cwd=BASE, capture_output=True, text=True,
                      encoding="utf-8", errors="replace", timeout=180)
        _gout = (_gp.stdout or "") + (_gp.stderr or "")
        print(f"[gate] rc={_gp.returncode} " + (_gout.strip().splitlines()[-1][:120] if _gout.strip() else "无输出"))
    except Exception as _e:
        print(f"[gate] 门禁运行失败(不阻塞): {_e}")

    # ── 数据增强 (2026-12-08): 球员真实分钟数 + 赛前最终名单 ──
    try:
        from nba_player_minutes import collect as _pm_collect
        _pm_collect(quiet=True)
        print("[minutes] 真实分钟采集完成")
    except Exception as _e:
        print(f"[minutes] 采集失败(不阻塞): {_e}")
    try:
        from nba_final_roster import collect as _fr_collect
        _fr_collect(predict_date.strftime("%Y-%m-%d"))
    except Exception as _e:
        print(f"[final_roster] 采集失败(不阻塞): {_e}")

    day = match_ledger(load_json(LEDGER, []), predict_date)
    if not day:
        print(f"[report] no ledger rows for {predict_date}, nothing to report")
        return

    games = fetch_jingcai()
    src_note = "jingcai"
    # 竞彩页用北京比赛日（美东+1），台账用美东日期
    jc_date = (date_et + timedelta(days=1)).strftime("%Y-%m-%d")
    jc_games = [g for g in games if g.get("date") == jc_date]
    # 合并而非"或"：500网有的用500网，没有的用ESPN补（修复：只显示1场的问题）
    espn_games = fetch_espn_odds(date_et)
    # 去重合并：用英文队名做键（500网中文→CN2EN转英文）
    jc_keys = set()
    for g in jc_games:
        ae = CN2EN.get(g.get("away_cn",""), g.get("away_en",""))
        he = CN2EN.get(g.get("home_cn",""), g.get("home_en",""))
        jc_keys.add((ae, he))
    for g in espn_games:
        key = (g.get("away_en",""), g.get("home_en",""))
        if key not in jc_keys:
            jc_games.append(g)
    games = jc_games
    if games and games[0].get("src") == "espn":
        src_note = "espn"

    rows = load_csv_rows()
    rows26 = [r for r in rows if r.get("season") == "2026-27"]
    rec26 = season_records(rows26)
    # HF 数据周更滞后: 用 ESPN 近 4 日已完赛 + 台账已结算场补齐其后战绩 (去重)
    csv_max = max((r["date_et"] for r in rows26), default="")
    seen = set()
    for dd in range(1, 5):
        _d = date_et - timedelta(days=dd)
        if _d.isoformat() <= csv_max:
            continue
        try:
            for g in NP.espn_scoreboard(NP.espn_date(_d)):
                away_en, home_en, asc, hsc, status = g
                if "Final" not in (status or ""):
                    continue
                key = (_d.isoformat(), away_en, home_en)
                if key in seen:
                    continue
                seen.add(key)
                if hsc > asc:
                    rec26[home_en][0] += 1; rec26[away_en][1] += 1
                else:
                    rec26[away_en][0] += 1; rec26[home_en][1] += 1
                rec26[home_en][2] += hsc - asc; rec26[away_en][2] += asc - hsc
        except Exception:
            pass
    for r in load_json(LEDGER, []):
        if (r.get("scored") and r.get("game_date", "") > csv_max
                and r.get("actual_margin") is not None):
            hh, aa = r["home"], r["away"]
            key = (r.get("game_date"), aa, hh)
            if key in seen:
                continue
            seen.add(key)
            am = int(r["actual_margin"])
            if am > 0:
                rec26[hh][0] += 1; rec26[aa][1] += 1
            else:
                rec26[aa][0] += 1; rec26[hh][1] += 1
            rec26[hh][2] += am; rec26[aa][2] -= am
    # 伤病: 双格式解析(球员级优先, 队伍级兑底) 2026-10-28
    injuries, inj_audit = {}, {}
    if a.injury:
        injuries, inj_audit = NP.resolve_injury(a.injury, list(rec26.keys()))
        injuries = NP.resolve_adjustments(injuries, list(rec26.keys()))
    analyzed = enrich(games, day, rows, rec26, injuries, SIGMA_DEFAULT, inj_audit,
                      espn_open=fetch_espn_odds_full(date_et))
    if not analyzed:
        print("[report] games fetched but no ledger match; check names")
        return
    try:
        bpi = fetch_espn_bpi(date_et)      # 提前抓取: writeback 需要赛前 BPI 入台账 (2026-11-10)
    except Exception as e:
        print(f"[bpi] failed: {e}")
        bpi = {}
    writeback_stars(date_et, analyzed, bpi=bpi)      # 星级/信号/BPI 入账 → 对账后可做星级与 BPI 校准
    note, evo_md = evolve(load_json(LEDGER, []), rows)
    # 投资收益数据先重建 (2026-11-10 ⑤节): build_track 纯文件操作幂等, 今晨结算即时反映进简报;
    # 写盘后的 JT.run 再以新简报刷新独立追踪表
    try:
        import nba_jc_track as JT
        JT.build_track(quiet=True)
    except Exception as _e:
        print(f"[jc-track] 嵌入前重建跳过: {_e}")
    md = build_report(date_et, analyzed, evo_md, injuries, bpi=bpi)
    fn = os.path.join(BASE, f'nba_report_{date_et.strftime("%Y%m%d")}.md')
    with open(fn, "w", encoding="utf-8") as f:
        f.write(md)
    # 保存 analyzed 数据供 HTML 报告生成（含近况/交手/伤停/盘口/定价/融合概率）
    try:
        analyzed_fn = os.path.join(BASE, f'nba_analyzed_{date_et.strftime("%Y%m%d")}.json')
        with open(analyzed_fn, "w", encoding="utf-8") as f:
            json.dump(analyzed, f, ensure_ascii=False)
    except Exception:
        pass
    # 深色网页版简报 (2026-11-10 用户选定: md 为唯一事实源, html 仅渲染; 每日自动, 失败不影响主流程)
    try:
        fn_html = fn[:-3] + ".html"
        with open(fn_html, "w", encoding="utf-8") as f:
            f.write(md_to_html(md))
        print(f"[report] 网页版简报已生成 → {fn_html}")
    except Exception as _e:
        print(f"[report] 网页版生成跳过: {_e}")
    # 纸本纪事视觉卡片 (2026-12-04 用户要求: 简报也这样呈现 + 最优选择行)
    try:
        fn_card = fn[:-3] + "_card.html"
        card_html = generate_visual_card(date_et, analyzed)
        with open(fn_card, "w", encoding="utf-8") as f:
            f.write(card_html)
        print(f"[report] 视觉卡片已生成 → {fn_card}")
    except Exception as _e:
        print(f"[report] 视觉卡片生成跳过: {_e}")
    print(f"[report] {len(analyzed)} games, src={src_note}, saved={fn}")
    # 2026-11-07 竞彩赔率快照 + ⭐重点串100元追踪表 (幂等, 失败不影响主流程)
    try:
        import nba_jc_track as JT
        JT.run(do_snap=True, do_track=True, quiet=True)
        print("[jc-track] 竞彩快照+追踪表已更新")
    except Exception as _e:
        print(f"[jc-track] 跳过: {_e}")


def writeback_stars(date_et, analyzed, bpi=None):
    """把星级/信号/BPI 对照写回台账对应记录 (对账后供 evolve 做星级与 BPI 分桶校准)
    2026-11-10 新增: bpi_home (ESPN Matchup Predictor 主队胜率%) 入台账 →
    BPI 对照分桶自今日起积累 (历史场无赛前 BPI, 无法补录)"""
    led = load_json(LEDGER, [])
    ds = date_et.strftime("%Y-%m-%d")
    changed = False
    for x in analyzed:
        b = (bpi or {}).get(f'{x["away_en"]}||{x["home_en"]}')
        for e in led:
            if (e.get("game_date") == ds and e.get("away") == x["away_en"]
                    and e.get("home") == x["home_en"] and not e.get("scored")):
                if e.get("stars") != x["stars"] or e.get("sig") != x["sig"]:
                    e["stars"] = x["stars"]
                    e["sig"] = x["sig"]
                    changed = True
                if b and e.get("bpi_home") != b.get("home"):
                    e["bpi_home"] = b.get("home")     # 主队胜率 % (赛前快照)
                    changed = True
    if changed:
        save_json(LEDGER, led)


# ---------------------------------------------------------------- 全自动预测链
def autopredict(date_et=None):
    """2026-11-07 打包: 一键无人值守预测链（替代 14:00 任务的 8 步人肉命令）
    对账+进化 → EPM 刷新(失败沿用缓存) → ESPN 伤病自动拼串 → --predict → injury_days
    设计要点:
      · 伤病串只覆盖当日参赛队, Out/Doubtful/Questionable 三档入串 (Day-To-Day=接近复出, 排除)
      · roster 权威映射纠正 ESPN 伤病接口挂错队问题 (复用 nba_injury_alert.fetch_espn_injuries)
      · 每步失败降级继续并在简报注明, 不中断主链 (对齐"某步网络失败跳过该步"惯例)
    """
    date_et = date_et or datetime.now(ET).date()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    notes = []

    # --- 1) 对账 + 进化 ---
    rc, out = run_predict(["--score"])
    print(f"[auto/score] rc={rc}")
    if rc != 0:
        notes.append("对账子进程异常(rc=%d), 已跳过" % rc)

    # --- 2) HF 更新 (仅周一; 子进程跑完自动进交互模式, stdin 喂 q 干净退出) ---
    try:
        if date_et.weekday() == 0:
            p = subprocess.run([sys.executable, os.path.join(BASE, "nba_predict.py"), "--update"],
                               input="\n\nq\n", capture_output=True, text=True,
                               encoding="utf-8", errors="replace", cwd=BASE, timeout=300)
            print(f"[auto/update] rc={p.returncode} (周一 HF 数据集刷新)")
    except Exception as e:
        notes.append(f"HF 更新跳过: {e}")

    # --- 3) EPM 刷新 (失败沿用旧缓存, 引擎有兜底链) ---
    try:
        p = subprocess.run([sys.executable, os.path.join(BASE, "nba_epm_fetch.py")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=BASE, timeout=120)
        ok = p.returncode == 0
        print(f"[auto/epm] rc={p.returncode}" + ("" if ok else " (失败, 沿用旧缓存)"))
        if not ok:
            notes.append("EPM 源抓取失败, 已沿用旧缓存折算影响分")
    except Exception as e:
        notes.append(f"EPM 刷新跳过: {e}")
        print(f"[auto/epm] 跳过: {e}")

    # --- 4) ESPN 伤病 → 按参赛队自动拼球员级伤病串 ---
    inj_str = ""
    teams_of_day = set()
    try:
        sched = fetch_espn_odds(date_et)
        if sched:
            for g in sched:
                teams_of_day.add(g["away_en"]); teams_of_day.add(g["home_en"])
        else:
            notes.append("ESPN 赛程拉取失败, 伤病按全部伤员兜底过滤")
    except Exception as e:
        notes.append(f"ESPN 赛程异常: {e}")
    if not sched:
        print("[auto/sched] no ESPN schedule for date; 伤病拼串按全量过滤")
    try:
        from nba_injury_alert import fetch_espn_injuries
        cur = fetch_espn_injuries()          # {team_en: {player: {status, date}}}
        keep = ("Out", "Doubtful", "Questionable")
        parts = []
        for team_en, players in sorted(cur.items()):
            if teams_of_day and team_en not in teams_of_day:
                continue                      # 只带当日参赛队, 防漏队也防噪声
            names = ["%s:%s" % (nm, v["status"]) for nm, v in players.items()
                     if v.get("status") in keep]
            if names:
                parts.append("%s=%s" % (EN2CN.get(team_en, team_en), ";".join(names)))
        inj_str = ",".join(parts)
        n_players = sum(p.count(";") + 1 for p in parts)
        print(f"[auto/injury] 参赛队 {len(teams_of_day)} 支 | 伤员 {n_players} 人入串"
              + (f" | 未识别队 {len(cur) - len(parts)} 块(非参赛队)" if cur else ""))
        if not inj_str:
            notes.append("伤病端点空/全为 Day-To-Day, 本次预测无伤病参数")
    except Exception as e:
        notes.append(f"ESPN 伤病端点失败, 本次预测无伤病参数: {e}")
        print(f"[auto/injury] 失败: {e}")

    # --- 5) 预测 + 简报 (复用 --predict 全流程: 入账/竞彩/H2H/进化/报告) ---
    cmd = [sys.executable, os.path.join(BASE, "nba_daily_report.py"),
           "--predict", "--date", date_et.strftime("%Y-%m-%d")]
    if inj_str:
        cmd += ["--injury", inj_str]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=BASE, timeout=600)
    tail = (p.stdout or "")
    print("[auto/predict] " + tail.strip().replace("\n", "\n  "))
    if p.returncode != 0:
        print(tail[-1500:] + (p.stderr or "")[-800:])
        print("[auto] ⚠ predict 子进程失败, 见上方输出")
        return 1

    # --- 6) 伤病缺席时长采集 (幂等, 冻结校准数据底座, 不可跳过) ---
    try:
        p2 = subprocess.run([sys.executable, os.path.join(BASE, "nba_injury_days.py")],
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            cwd=BASE, timeout=180)
        line = (p2.stdout or "").strip().splitlines()
        print("[auto/inj-days] " + (line[0] if line else "rc=%d" % p2.returncode))
        if p2.returncode != 0:
            notes.append("伤病时长采集子进程异常")
    except Exception as e:
        notes.append(f"伤病时长采集跳过: {e}")

    # --- 7) 简报尾部补注自动链运行状况 ---
    if notes:
        fn = os.path.join(BASE, f'nba_report_{date_et.strftime("%Y%m%d")}.md')
        try:
            with open(fn, "a", encoding="utf-8") as f:
                f.write("\n## ⚙️ 自动链运行注记\n\n" + "\n".join("- " + t for t in notes) + "\n")
        except Exception:
            pass
    print("[auto] ✅ 全自动预测链完成: 对账→EPM→伤病拼串→预测入账→简报→时长采集"
          + (f" | 注记 {len(notes)} 条" if notes else ""))
    return 0


if __name__ == "__main__":
    if "--autopredict" in sys.argv:
        i = sys.argv.index("--autopredict")
        d = None
        if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
            d = datetime.strptime(sys.argv[i + 1], "%Y-%m-%d").date()
        sys.exit(autopredict(d))
    main()
