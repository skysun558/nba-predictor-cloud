# -*- coding: utf-8 -*-
"""
nba_daily_report.py 鈥?NBA 绔炲僵棰勬祴姣忔棩绠€鎶ユ墦鍖呭櫒 + 杩涘寲鏃ュ織
================================================================
鎶婃瘡鏃ユ祦绋嬫墦鍖呬负涓€鏉″懡浠わ紙閰嶅悎 nba_predict.py 浣跨敤锛夛細

  # 鏅ㄩ棿/14:00 瀵硅处 + 杩涘寲缁熻锛堣嚜鍔ㄨ皟 nba_predict.py --score锛?
  python nba_daily_report.py

  # 涓嬪崍锛氭悳浼ょ梾鍚庯紝涓€鏉″懡浠ゅ叆璐?鐢熸垚涓夋寮忕畝鎶?
  python nba_daily_report.py --predict --injury "闆烽渾:8.5,榄旀湳:5"

  # 浠呯敤鍙拌处宸叉湁鏁版嵁閲嶆柊鐢熸垚绠€鎶ワ紙涓嶉噸澶嶅叆璐︼級
  python nba_daily_report.py --report --date 2026-10-28

  # 寮哄埗杩涘寲鍒嗘瀽锛堟牎鍑?淇″彿婊氬姩缁熻锛屽啓 nba_evolution_log.json锛?
  python nba_daily_report.py --evolve

  # 浠呮姄鍙?鏌ョ湅 ESPN BPI 瀵圭収鑳滅巼锛堝閮ㄦā鍨嬶紝涓嶈繘鏈ā鍨嬶級
  python nba_daily_report.py --bpi --date 2026-10-30

杈撳嚭锛氬伐浣滃尯 nba_report_YYYYMMDD.md锛堜笁娈靛紡锛氭€昏〃/閫愬満绠€鏋?鏈€缁堟帹鑽?+ 杩涘寲绠€鎶ワ級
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

import nba_predict as NP   # 澶嶇敤鐞冨憳绾т激鐥呭紩鎿?ESPN 宸ュ叿 (2026-10-28 浼樺寲)
from nba_gate_core import value_signal, ev_pure, ev_tag, calib_ml, EV_LINE_ADMIT, EV_LINE_BREAK, MIN_ODDS, SPREAD_ODDS_ASSUME  # 鍗曚竴浜嬪疄婧?(2026-10-29 鎶藉彇; 2026-11-10 澧?calib_ml P 鏄犲皠)

# 渚挎惡鍖栦慨澶?(2026-11-04, 鍐荤粨鍚堣路鍩虹璁炬柦): 鐩爣鐢佃剳鑻ユ棤 tzdata/IANA 鏁版嵁,
# ZoneInfo 涓嶅彲鐢ㄣ€傚師鍥為€€鍐欐 -4(澶忎护鏃?, 鍐护鏃?11鏈垀3鏈?浼氬樊 1 灏忔椂,
# 瀵艰嚧缇庝笢姣旇禌鏃ュ垽瀹氬彲鑳介敊涓€澶┿€傛敼涓烘寜缇庡浗 DST 瑙勫垯鍔ㄦ€佹崲绠?
#   澶忎护鏃?= 3 鏈堢 2 涓懆鏃?2:00 ~ 11 鏈堢 1 涓懆鏃?2:00
from datetime import tzinfo as _tzinfo, date as _date

class _ETDST(_tzinfo):
    @staticmethod
    def _dst_dates(y):
        mar1, nov1 = _date(y, 3, 1), _date(y, 11, 1)
        start = mar1 + timedelta(days=(6 - mar1.weekday()) % 7 + 7)  # 3鏈堢2涓懆鏃?
        end = nov1 + timedelta(days=(6 - nov1.weekday()) % 7)        # 11鏈堢1涓懆鏃?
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
LIVE_CAL_N = 75   # 2026-11-04: 瀹炵洏缃俊搴﹀垎妗惰揪鍒版鏍锋湰鎵嶈繘鍏?鍙牎鍑?鍒ゅ畾(浠呭睍绀? 瑙ｅ喕鍚庢墠鍔?蟽/P)
ESPN_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event=%s"
BPI_CACHE = os.path.join(BASE, "nba_bpi_cache.json")
GATE_RERUN_LOG = os.path.join(BASE, "nba_gate_rerun.json")   # 2026-11-10: 鏅氶棿闂ㄧ瀹炰环澶嶈窇鏃ュ織
JT_TRACK_MD = os.path.join(BASE, "绔炲僵100鍏冭拷韪?md")          # 2026-11-10: 鎶曡祫鏀剁泭妯″潡鏁版嵁婧?(nba_jc_track 鐢熸垚)

# 绔炲僵涓枃绠€绉?-> 鍙拌处/CSV 鑻辨枃鍚?
CN2EN = {
    "鐑伀": "Miami Heat", "鑰侀拱": "Atlanta Hawks", "濂囨墠": "Washington Wizards",
    "楠戝＋": "Cleveland Cavaliers", "榛勮渹": "Charlotte Hornets", "娲诲": "Detroit Pistons",
    "76浜?: "Philadelphia 76ers", "姝ヨ鑰?: "Indiana Pacers", "榄旀湳": "Orlando Magic",
    "鐚涢緳": "Toronto Raptors", "灏煎厠鏂?: "New York Knicks", "鍏墰": "Chicago Bulls",
    "鐏": "Houston Rockets", "闆勯箍": "Milwaukee Bucks", "鍕囧＋": "Golden State Warriors",
    "妫灄鐙?: "Minnesota Timberwolves", "鎺橀噾": "Denver Nuggets", "楣堥箷": "New Orleans Pelicans",
    "椹埡": "San Antonio Spurs", "鐖靛＋": "Utah Jazz", "闆烽渾": "Oklahoma City Thunder",
    "鐙渚?: "Dallas Mavericks", "婀栦汉": "Los Angeles Lakers", "蹇埞": "Los Angeles Clippers",
    "鍥界帇": "Sacramento Kings", "鐏扮唺": "Memphis Grizzlies", "寮€鎷撹€?: "Portland Trail Blazers",
    "澶槼": "Phoenix Suns", "绡綉": "Brooklyn Nets", "鍑皵鐗逛汉": "Boston Celtics",
}
EN2CN = {v: k for k, v in CN2EN.items()}


# ---------------------------------------------------------------- 鍩虹宸ュ叿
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
    """鍘绘按褰掍竴锛氳繑鍥?(瀹㈤槦姒傜巼, 涓婚槦姒傜巼)"""
    ra, rh = 1.0 / oa, 1.0 / oh
    s = ra + rh
    return ra / s, rh / s


def run_predict(args):
    """璋?nba_predict.py 瀛愬懡浠わ紝杩斿洖 (returncode, stdout)"""
    cmd = [sys.executable, os.path.join(BASE, "nba_predict.py")] + args
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=BASE, timeout=300)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


# ---------------------------------------------------------------- 鏁版嵁閲囬泦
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
    """鎶?500 缃戠珵褰╃鐞冮〉锛圙BK锛夛紝杩斿洖 list[game]锛涘け璐ヨ繑鍥?[]"""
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
    """绔炲僵璁╁垎鑳滆礋瀹炰环 (500缃戝疄鏃? 鍗曡繘绋嬬紦瀛?; 鏈紑鍞?鏈敹褰曢€€鍥?SPREAD_ODDS_ASSUME
    2026-11-07 鐢ㄦ埛闇€姹? 缁勫悎涓茶禂鐜囬』涓虹珵褰╁疄浠疯€岄潪 1.75 鍋囪"""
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
    """ESPN 鐩樺彛蹇収(鍚?DK 寮€鐩樼嚎) 鈫?{(away_en, home_en): {...}}锛沘rchive=True 鏃跺綊妗ｅ埌
    nba_odds_history.json (鏀剁洏绾胯窡韪? 寮€鐩樷啋褰撳墠绉诲姩鏂瑰悜鐨勭爺绌舵暟鎹? 姣忔鎶撳彇瀛樹竴鏉?"""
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
    """澶囩敤锛欵SPN 璁板垎鏉垮彇 DraftKings 绾匡紙鍥介檯鐩橈級"""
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
    abbr_map = {  # ESPN abbreviation -> 鑻辨枃鍏ㄥ悕锛堜笌鍙拌处涓€鑷达級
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
        # 2026-11-10 淇(鍦烘婧愪笌璧旂巼瑙ｈ€? 鐢ㄦ埛鎵瑰噯): 姝ゅ墠 odds 涓虹┖鐩存帴 continue, 鏈寕鐩樺彛
        # 鍦烘琚潤榛樹涪寮?鈫?11-09 鐨?304/306/309 涓夊満姘镐箙缂鸿处(婊＄櫨棰勬湡钀界┖鏍瑰洜)銆備慨澶嶅悗
        # 鏃犵洏鍙ｅ満娆＄収甯歌繑鍥?line/total=None), 鐩樺彛鐢?--pick 渚?espn_odds_for 鐙珛鏌ヨ,
        # 璧涘悗缂虹嚎鐢?backfill_mkt_spread 浠?HF/蹇収鍥炲～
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
        # details 濡?"ATL -3.5"锛堣鍒嗘柟缂╁啓, 鏁板€?璇ラ槦鑷韩璁╁垎绾? 璐?璇ラ槦璁╁垎锛?
        # 2026-11-03 淇: 鍘熶袱鍒嗘敮绗﹀彿鍐欏弽鈥斺€斾富闃?璁╁垎鏂规椂 line_home 搴斿彇 val(璐? 鑰岄潪 -val,
        # 瀹㈤槦=璁╁垎鏂规椂涓婚槦鍙楄搴斿彇 -val(姝?; 淇鍓?espn 鍏滃簳婧愮殑璁╁垎绾垮叏鍙?绔炲僵鏈寕鐩樻椂棣栨鍚敤鏆撮湶),
        # 涓?nba_predict.espn_odds_for 鍚屽彛寰? 鍙?fav 鍖归厤鏀?in home_ab 瀹瑰繊鍚岄槦澶氱缉鍐?SA/SAS)
        mm = re.match(r"^(\w+)\s+([+-]?\d+\.5)$", det.strip())
        line_home = None
        if mm and mm.group(1):
            fav = mm.group(1).upper()
            val = float(mm.group(2))
            home_ab = [k for k, v in abbr_map.items() if v == home]
            if home_ab and fav in home_ab:
                line_home = val       # 涓婚槦涓鸿鍒嗘柟: details 鍗充富闃熺嚎(璐?璁?
            else:
                line_home = -val      # 瀹㈤槦涓鸿鍒嗘柟: 涓婚槦鍙楄(姝?
        games.append({"num": "-", "date": d, "time": "", "home_cn": EN2CN.get(home, home),
                      "away_cn": EN2CN.get(away, away), "home_en": home, "away_en": away,
                      "rangfen": line_home, "total": ou,
                      "odds_away": None, "odds_home": None, "src": "espn"})
    return games


# ---------------------------------------------------------------- 鍒嗘瀽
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
                        "涓? if h == team_a else "瀹?, margin))
    det.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return w, [f"{d[1]} {d[2]}鍦?{d[3]:+d}" for d in det[:max_det]]


def match_ledger(ledger, date_et):
    return [r for r in ledger if r.get("game_date") == date_et.strftime("%Y-%m-%d")]


def fetch_espn_bpi(date_et, force=False):
    """ESPN BPI 瀵圭収鏁版嵁 (2026-10-31): 鍗曞満 summary 绔偣 predictor.gameProjection
    = ESPN Matchup Predictor 妯″瀷鑳滅巼%锛堜笌涓枃濯掍綋鎼繍鐨?ESPN 棰勬祴鑳滅巼"鍚屾簮锛夈€?
    鐢ㄩ€旓細绠€鎶モ憼鎬昏〃/鈶＄畝鏋愮殑澶栭儴妯″瀷瀵圭収鍒楋紝涓嶈繘鏈ā鍨?闂ㄧ锛堝弬鏁板喕缁撲护涓嶅彈褰卞搷锛夈€?
    缂撳瓨 nba_bpi_cache.json: {缇庝笢鏃ユ湡: {"瀹|涓?: {away,home,ts}}}锛?
    鍚屾棩姣忓満 1 灏忔椂鍐呭鐢紱鍗曞満鎶撳彇澶辫触淇濈暀鏃у€硷紝鍏ㄥけ璐ヤ笉瑕嗙洊缂撳瓨銆?""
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
            if not pred:      # 璁板垎鏉块€氬父鏃?predictor, 閫€鍥炲崟鍦?summary 绔偣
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
        day.update(out)      # 鍗曞満澶辫触鏃朵繚鐣欐棫鍊?
        cache[key] = day
        for k in sorted(cache.keys())[:-10]:   # 鍙暀鏈€杩?10 涓瘮璧涙棩
            del cache[k]
        save_json(BPI_CACHE, cache)
    return day


def bpi_note(x, bpi):
    """鈶¤妭 ESPN BPI 瀵圭収鍙ワ細涓夋柟锛堟ā鍨?鏈烘瀯/ESPN锛夋柟鍚戜笌鍋忓樊鐨勫ぇ鐧借瘽鏍囨敞"""
    b = (bpi or {}).get(f'{x["away_en"]}||{x["home_en"]}')
    if not b:
        return None
    bph = b["home"] / 100.0
    fav = lambda t: x["home_cn"] if t >= 0.5 else x["away_cn"]
    d_me = x["p_home"] - bph          # 妯″瀷 - ESPN (涓婚槦瑙嗚)
    d_ei = bph - x["p_fair_home"]     # ESPN - 鏈烘瀯
    if fav(x["p_home"]) != fav(bph):
        note = f'ESPN 绔檣fav(bph)}涓€杈癸紝涓庢ā鍨嬬浉宸︼紙宸?{abs(d_me) * 100:.0f}pp锛夆€斺€斾笁鏂瑰垎姝э紝璋ㄦ厧鍙傝€?
    elif abs(d_ei) >= 0.10:
        note = f'ESPN 姣旀満鏋勬洿鐪嬪ソ{fav(bph)}锛堝樊 {abs(d_ei) * 100:.0f}pp锛?
    elif abs(d_me) >= 0.10:
        note = f'ESPN 姣旀ā鍨嬫洿鐪嬪ソ{fav(bph)}锛堝樊 {abs(d_me) * 100:.0f}pp锛?
    else:
        note = "涓夋柟鍚屽悜"
    return f'- ESPN BPI锛歿x["away_cn"]} {b["away"]:.0f}% / {x["home_cn"]} {b["home"]:.0f}%鈥斺€攞note}'


def enrich(games, ledger_day, rows, rec26, injuries, sigma, inj_audit=None, espn_open=None):
    """鍚堝苟 绔炲僵/ESPN 鏁版嵁 + 鍙拌处棰勬祴 + H2H/鎴樼哗锛岃緭鍑哄垎鏋愯"""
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
        margin = rec.get("margin", 0.0)                      # 妯″瀷锛氫富闃熷噣鑳滐紙涓昏瑙掞級
        p_home = rec.get("p_home", 50.0) / 100.0
        line_home = g.get("rangfen")                          # 绔炲僵璁╁垎绾匡紙涓昏瑙掞紝璐?璁╋級
        mkt_margin = -line_home if line_home is not None else None
        div = (margin - mkt_margin) if mkt_margin is not None else None
        oa, oh = g.get("odds_away"), g.get("odds_home")
        if oa and oh:
            pa, ph = fair_probs(oa, oh)
        else:
            pa, ph = 1 - p_home, p_home
        edge = p_home - ph                                    # 妯″瀷-鏈烘瀯锛堜富闃熻瑙? pp/100锛?
        # 璁╁垎瑕嗙洊锛堟帹鑽愭柟鍚戦偅渚э級
        cov_home = norm_cdf((margin + line_home) / sigma) if line_home is not None else None
        cov_away = (1 - cov_home) if cov_home is not None else None
        # 淇″彿鍒嗙被
        if div is not None and div <= -3:
            sig = "fade"       # 妯″瀷鐪嬩綆涓婚槦锛堝闃熻鐩栧己淇″彿锛?
        elif div is not None and div >= 3:
            sig = "fade_home"  # 妯″瀷鐪嬮珮涓婚槦
        else:
            sig = "neutral"
        # 2026-12 瀹¤: 鍒犻櫎 脳1.10/脳0.75/灏侀《 绛夋媿鑴戣涔樺瓙銆?
        # cov_adj 蹇呴』鏄閫変晶鐨勭湡瀹炴鎬佽鐩栨鐜? 鏂瑰悜鍋忓ソ鍙繘鏄熺骇灞曠ず, 涓嶈繘 EV銆?
        cov_adj = max(cov_home, cov_away) if cov_home is not None else None
        # 鏄熺骇锛氱湅浣庝俊鍙锋渶寮哄彲缁欎笁鏄燂紱鐪嬮珮鏂瑰悜鎵撴姌鏈€澶氫袱鏄燂紱妯″瀷缈诲悜鍐烽棬鏂?鍗氬喎馃幉
        mkt_fav_home = ph >= 0.5
        model_fav_home = p_home >= 0.5
        if sig == "fade":
            stars = "猸愨瓙猸? if (cov_adj or 0) >= 0.60 else "猸愨瓙"
        elif sig == "fade_home":
            # 2026-11-10 瑙ｅ皝鏍″噯鈶?鐢ㄦ埛鎵瑰噯): 鐪嬮珮妗ｆ亽 猸愩€傚疄鐩樹緷鎹?n=24): |edge|鈮?.08 鐨?
            # "寮虹湅楂?猸愨瓙瀛愰泦瑕嗙洊浠?9/18(50%), 寮辩湅楂樷瓙瀛愰泦鍙嶈€?5/6(83%) 鈥?妯″瀷 edge 瓒婂ぇ
            # 瓒婅繃搴﹁嚜淇?涓庤冻鐞冧晶鍚屾瀯); 猸愨瓙 妗?90% 鐢辩湅楂樻瀯鎴愯嚧鍏ㄦ。 10/20=50%銆?
            # 闄嶆槦鍚?猸愨瓙 浠呭墿 fade 浣庤鐩?瓒呴浠峰€煎満, 鏄熺骇涓庝俊鍙锋《鑰﹀悎瑙ｈ€︺€?00 鍦哄妫€
            stars = "猸?
        elif abs(edge) >= 0.08 and mkt_fav_home != model_fav_home:
            stars = "馃幉"     # 妯″瀷绔欏埌鏈烘瀯鍐烽棬鏂?= 鐪熷崥鍐?
        elif edge >= 0.08:
            # 妯″瀷姣旀満鏋勬洿鐪嬪ソ鐑棬涓婚槦 鈫?瓒呴浠峰€?鐑棬鏂瑰悜)
            stars = "猸愨瓙猸? if p_home >= 0.75 else "猸愨瓙"
        elif edge <= -0.08:
            # 妯″瀷姣旀満鏋勬洿鐪嬪ソ鐑棬瀹㈤槦 鈫?瓒呴浠峰€?
            stars = "猸愨瓙猸? if p_home <= 0.25 else "猸愨瓙"
        else:
            stars = "猸?
        hw, hl, hd = rec26.get(home_en, [0, 0, 0])
        aw, al, ad = rec26.get(away_en, [0, 0, 0])
        hw2 = h2h(away_en, home_en, rows)
        # 浼ゅ仠鏂囨湰: 浼樺厛璇诲彴璐﹂殢棰勬祴鍏ヨ处鐨勭悆鍛樼骇瀹¤(鏁版嵁璺熼娴嬭蛋), 鍛戒护琛屽弬鏁板厬搴?
        e_audit = rec.get("inj_audit") or {}
        inj_bits = []
        for side, team_en in (("瀹?, away_en), ("涓?, home_en)):
            key = "away" if side == "瀹? else "home"
            det = e_audit.get(key) or inj_audit.get(team_en)
            if det:
                def _f(d):
                    if isinstance(d, dict):
                        tag = "锛?s锛? % d["src"] if d.get("src") and d.get("src") != "鎵嬪伐" else ""
                        return "%s[%s]%.1f%s" % (d.get("player", ""), d.get("status", ""), d.get("pts", 0.0), tag)
                    return "%s[%s]%.1f" % (d[0], d[1], d[3])
                inj_bits.append("%s闃熶激鍋? %s" % (side, ", ".join(_f(d) for d in det)))
            elif injuries.get(team_en):
                inj_bits.append("%s闃熶激鐥呰皟鏁?-%.1f" % (side, injuries[team_en]))
        inj_txt = "锛?.join(inj_bits) if inj_bits else "鏃犻噸澶ф柊澧?
        roster_txt = rec.get("roster_desc") or ""
        # 鏀剁洏绾胯窡韪? DK 寮€鐩?褰撳墠 (ESPN), 涓庣珵褰╃嚎骞跺垪灞曠ず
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
                    "home_rec": f"{hw}鑳渰hl}璐?鍑€鑳渰hd:+d}", "away_rec": f"{aw}鑳渰al}璐?鍑€鑳渰ad:+d}",
                    "h2h": hw2,
                    # 鍥涚淮搴﹀瓧娈?
                    "home_score": rec.get("home_score"), "away_score": rec.get("away_score"),
                    "confidence": rec.get("confidence"), "sd_dynamic": rec.get("sd_dynamic"),
                    "fused_prob": rec.get("fused_prob"),
                    "conf_sigma": rec.get("conf_sigma")})
    return out


def p_model_high(p_home, edge):
    return (p_home >= 0.75) or (p_home < 0.5 and edge <= -0.08)


CN2EN_T = CN2EN  # 閫忎紶鍒悕


def rec_direction(x):
    """鎬昏〃'鎺ㄨ崘'鍒楋細pick 鍦哄甫猸愬墠缂€锛涚湅楂樻柟鍚戞敞鏄庢墦鎶橈紱鍗氬喎=妯″瀷缈诲悜鍐烽棬鏂?""
    side = x["home_cn"] if x["p_home"] >= 0.5 else x["away_cn"]
    if x["pick"] and x.get("pick_dir"):
        # 2026-11-05 淇(鑷敓浜х増绉绘): 璁╁垎鎺ㄨ崘鏂瑰悜浠?pick_desc 瀹為檯鏂瑰悜涓哄噯鈥斺€攆ade 鍦烘ā鍨嬭儨鐜囩珯涓婚槦
        # 浣嗘帹鑽愬闃熻鍒嗚鐩? 鍘?p_home 闃堝€间細鎶婃柟鍚戞樉绀哄弽 (鎬昏〃猸愬媷澹儨 vs 鈶㈢儹鐏?6.5 鐭涚浘, 璇涓嬫敞)
        d = (x.get("pick_desc") or "").split("瑕嗙洊鐩樺彛")[0].strip()
        if x["pick_dir"] == "璁╁垎" and d:
            return f'猸恵d}[璁╁垎]'
        return f'猸恵side}鑳淸{x["pick_dir"]}]'
    if x["sig"] == "fade_home":
        return f'鍊惧悜{side}鑳?鐪嬮珮)'
    if x["stars"] == "馃幉":
        return f'馃幉{side}鑳?妯″瀷鍙嶈浆)'
    return f'{side}鑳?


# ---------------------------------------------------------------- 绠€鎶ョ敓鎴?
def star_sort_key(x):
    order = {"猸愨瓙猸?: 0, "猸愨瓙": 1, "馃幉": 3, "猸?: 2}
    return (order.get(x["stars"], 9), -abs(x["edge"]))


def generate_visual_card(date_et, analyzed):
    """鐢熸垚绾告湰绾簨椋庢牸瑙嗚鍗＄墖 (HTML)銆?

    涓?md 绠€鎶ヤ簰琛? md 鏄敮涓€浜嬪疄婧? 姝ゅ崱鐗囨槸瑙嗚鍛堢幇灞傘€?
    鍖呭惈: 棰勬祴鎬昏〃 + 鏈€浼橀€夋嫨琛?(鎺ㄨ崘 + 鐞嗙敱)銆?
    """
    bt = date_et.strftime("%Y-%m-%d")
    bj = (date_et + timedelta(days=1)).strftime("%m-%d")

    # 鎺掑簭: 鎸夌疆淇″垎闄嶅簭
    sorted_games = sorted(analyzed, key=lambda x: -x.get("conf_score", 0) if isinstance(x.get("conf_score"), (int, float)) else 0)

    # 琛ㄦ牸琛岋紙鍥涚淮搴︼級
    rows_html = []
    for x in sorted_games:
        away_cn = x.get("away_cn", x.get("away", ""))
        home_cn = x.get("home_cn", x.get("home", ""))
        p_home = x.get("p_home", 50) or 50
        p_away = 100 - p_home
        margin = x.get("margin", 0) or 0
        total = x.get("pred_total") or x.get("mkt_total") or "鈥?
        # 棰勬祴姣斿垎
        t = total if isinstance(total, (int, float)) else 230
        hs = round((t + margin) / 2)
        as_ = round((t - margin) / 2)
        # 淇″績
        abs_m = abs(margin)
        if abs_m >= 10: conf = "楂?
        elif abs_m >= 5: conf = "涓?
        else: conf = "浣?
        # 澶氭簮鍏辫瘑
        fused = x.get("fused_prob")
        if fused:
            consensus = "涓夋簮鍚屽悜" if len(fused.get("sources", {})) == 3 else "鍙屾簮"
            for v in fused.get("sources", {}).values():
                if v < 0.5:
                    pass
            dirs = [v >= 0.5 for v in fused.get("sources", {}).values()]
            if len(dirs) >= 2 and len(set(dirs)) == 1:
                consensus = "涓夋簮鍚屽悜" if len(dirs) == 3 else "鍙屾簮鍚屽悜"
            else:
                consensus = "婧愰棿鍒嗘"
            fused_s = f"{fused['fused']:.0%}"
        else:
            consensus = "寰呮帴鍏?
            fused_s = "鈥?
        rows_html.append(
            f"<tr><td>{away_cn} @ {home_cn}</td>"
            f"<td>{away_cn} {as_}:{hs} {home_cn}</td>"
            f"<td>{margin:+.1f}</td>"
            f"<td>{conf}</td>"
            f"<td>{fused_s}锛坽consensus}锛?/td></tr>"
        )

    # 鏈€浼橀€夋嫨: 缃俊鍒嗘渶楂樼殑涓€鍦?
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
        # 鎺ㄨ崘鏂瑰悜
        fav = home_cn if p_home > 50 else away_cn
        fav_en = best.get("home_en", "") if p_home > 50 else best.get("away_en", "")
        # 鐞嗙敱
        reasons = []
        if p_home >= 65 or p_away >= 65:
            reasons.append(f"鏍″噯鍚庤儨鐜?{max(p_home, p_away):.0f}%锛岄珮缃俊")
        if div is not None and abs(div) >= 3:
            if div <= -3:
                reasons.append(f"妯″瀷姣斿競鍦烘洿鐪嬪ソ{fav} {abs(div):.1f} 鍒嗭紙鐪嬩綆鐑棬锛屽己淇″彿锛?)
            elif div >= 3:
                reasons.append(f"妯″瀷姣斿競鍦烘洿鐪嬪ソ{fav} {abs(div):.1f} 鍒嗭紙鐪嬮珮鏂瑰悜锛?)
        if sig == "fade":
            reasons.append("fade 淇″彿锛堝洖娴?76% 鍛戒腑鐜囷級")
        if not reasons:
            reasons.append(f"涓庡競鍦烘柟鍚戜竴鑷达紝缃俊鍒?{best.get('conf_score', 0):.2f}")
        reason_text = "锛?.join(reasons)

        # 鍒嗘睜鍙拌处淇℃伅锛堢敎鐐瑰尯/閫嗚鍖?璁╁垎delta/鐩樺彛姣斿锛?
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
                pool_html = '<h3>鍒嗘睜鍙拌处</h3>'
                if _sweet:
                    pool_html += f'<p><strong>鐢滅偣鍖?/strong> {len(_sweet)} 鑵匡紙鏂瑰悜鍛戒腑 75.6%锛岄噸鐐规帹鑽愶級</p>'
                    for l in _sweet[:3]:
                        nm = l["home"] if l["side"] == "home" else l["away"]
                        gap = l.get("dk_gap")
                        gap_s = ""
                        if gap:
                            if gap[1] > 0.02:
                                gap_s = f"锛堢珵褰╅珮{gap[1]:.2f}路閰嶉鍑忥級"
                            elif gap[1] < -0.02:
                                gap_s = f"锛堢珵褰╀綆{abs(gap[1]):.2f}路绾㈠埄锛?
                        pool_html += f'<p>  {nm} @{l.get("odds_ml",0):.2f}锝淒K鍏钩{gap[0] if gap else "鈥?}{gap_s}</p>'
                if _spr:
                    pool_html += f'<p><strong>璁╁垎瑙傚療姹?/strong> {len(_spr)} 鑵匡紙delta鈭圼1.5,4.5]锛孉TS 69%锛?/p>'
                if _contra:
                    pool_html += f'<p><strong>閫嗚鍖?/strong> {len(_contra)} 鑵匡紙鍙璐︿笉涓嬫敞锛屾柟鍚?50%锛?/p>'
        except Exception:
            pass

        _t = total if isinstance(total, (int, float)) else 230
        _as = round((_t - margin) / 2)
        _hs = round((_t + margin) / 2)
        best_html = f"""
  <h3>鏈€浼橀€夋嫨</h3>
  <p><strong>{away_cn} @ {home_cn}</strong> 鈫?鎺ㄨ崘 <strong>{fav}</strong></p>
  <p>銆愭柟鍚戙€憑fav} 鑳滅巼 {max(p_home, p_away):.0f}%</p>
  <p>銆愬箙搴︺€戦娴嬭鍒?{margin:+.1f}锝滈娴嬫瘮鍒?{away_cn} {_as}:{_hs} {home_cn}</p>
  <p>銆愪俊蹇冦€憑'楂? if abs(margin)>=10 else '涓? if abs(margin)>=5 else '浣?}</p>
  <p>銆愬婧愬叡璇嗐€憑fused_s if best.get('fused_prob') else '寰呮帴鍏?}</p>
  <p>鐞嗙敱锛歿reason_text}</p>
  {pool_html}
"""

    card = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NBA 棰勬祴绠€鎶?路 {bj}</title>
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
  <h2>NBA 棰勬祴绠€鎶?路 鍖椾含 {bj}</h2>
  <p>妯″瀷 v1.0 + 璁粌闂幆鏍″噯</p>
  <table>
    <tr><th>瀵归樀</th><th>棰勬祴姣斿垎</th><th>璁╁垎</th><th>淇″績</th><th>澶氭簮鍏辫瘑</th></tr>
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
    # 棰勬祴甯傚満淇″彿鏁版嵁锛坣ba-volume 浠撳簱, 澶辫触闄嶇骇涓虹┖锛?
    vol_data = {}
    try:
        from nba_volume_bridge import fetch_volume_data, volume_features_for_game, format_volume_signal
        vol_data = fetch_volume_data()
    except Exception:
        pass
    L.append(f"# 馃弨 NBA 绔炲僵棰勬祴绠€鎶?路 缇庝笢 {bt} / 鍖椾含 {bj} 鏅╘n")
    src = rows_analyzed[0]["src"] if rows_analyzed else "espn"
    # 鎵规鐗堟湰璇氬疄鏍囨敞: 鍙拌处 entry 鐨?model_version (v1.0 灏佽璧峰叆璐?;
    # 鏃ф壒娆℃棤鎴?鈫?娉ㄦ槑棰勬祴涓烘棫鍙ｅ緞, 绠€鎶ユ覆鏌撳眰 (鏄熺骇/EV/鎶曡祫鏀剁泭) 浠嶆槸褰撳墠浠ｇ爜
    _bvs = sorted({x.get("model_version") for x in rows_analyzed if x.get("model_version")})
    if _bvs:
        _ver = "銆?.join(_bvs) + "锛堝皝瑁呭喕缁撶増锛涘弬鏁板彉鏇撮』纭锛?
    else:
        _ver = NP.MODEL_VERSION + "锛堟湰鎵规棰勬祴鍏ヨ处鏃╀簬灏佽锛屽垎宸?鑳滅巼涓烘棫鍙ｅ緞锛涙槦绾?EV/鎶曡祫鏀剁泭涓烘柊鍙ｅ緞锛?
    L.append(f"> 妯″瀷鐗堟湰锛?*{_ver}**锝?
              f"鏁版嵁婧愶細妯″瀷 nba_predict.py锛堟敹鐩樿瘎鍒嗗厛楠?ESPN 鏃ユ洿鍔ㄦ€佺姸鎬?鐞冨憳绾т激鐥?浼戣禌鏈熼樀瀹逛慨姝?琛岀▼/鑳岄潬鑳岋級锝?
              f"璧旂巼/璁╁垎绾匡細{'500缃戠珵褰? if src == 'jingcai' else 'ESPN/DraftKings锛堢珵褰╂湭鎶撳埌锛屽鐢ㄦ簮锛?}"
              f"锝滅洏鍙ｇЩ鍔細ESPN/DK 寮€鐩樷啋褰撳墠锝滀氦鎵嬩笌鎴樼哗锛欻F 鏁版嵁闆?ESPN 杩?4 鏃?
              f"锝淓SPN BPI锛氬閮ㄩ樀瀹圭骇妯″瀷鑳滅巼瀵圭収锛堜笉杩涙湰妯″瀷锛塡n")

    # ---- 鈶?鎬昏〃
    L.append("## 鈶?棰勬祴鎬昏〃\n")
    L.append("| 缂栧彿 | 瀵归樀锛堝 @ 涓伙級 | 鐙耽璧旂巼 瀹?涓?| 鏈烘瀯鑳滅巼 | 妯″瀷鑳滅巼 | ESPN BPI | 杩戜袱瀛ｄ氦鎵?| 鎺ㄨ崘 |")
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

    # ---- 鈶?閫愬満绠€鏋愶紙鍥涚淮搴︼細鏂瑰悜+骞呭害+淇″績+澶氭簮鍏辫瘑锛?
    L.append("## 鈶?閫愬満绠€鏋愶紙鍥涚淮搴︼級\n")
    for x in sorted(rows_analyzed, key=lambda r: r["num"]):
        # ---- 缁村害1: 鏂瑰悜 ----
        p_home = x.get("p_home", 50) or 50
        p_away = 100 - p_home
        if p_home >= 65:
            direction = f"涓婚槦 {x['home_cn']}锛坽p_home:.0f}%锛?
        elif p_away >= 65:
            direction = f"瀹㈤槦 {x['away_cn']}锛坽p_away:.0f}%锛?
        elif p_home >= 55:
            direction = f"涓婚槦 {x['home_cn']} 鍋忕儹锛坽p_home:.0f}%锛?
        elif p_away >= 55:
            direction = f"瀹㈤槦 {x['away_cn']} 鍋忕儹锛坽p_away:.0f}%锛?
        else:
            direction = f"鍧囧娍锛堜富{p_home:.0f}% / 瀹p_away:.0f}%锛?

        # ---- 缁村害2: 骞呭害 ----
        margin = x.get("margin", 0) or 0
        total = x.get("pred_total") or x.get("mkt_total") or "鈥?
        hs = x.get("home_score")
        as_ = x.get("away_score")
        if hs is not None and as_ is not None:
            score_s = f"棰勬祴姣斿垎 {x['away_cn']} {as_} : {hs} {x['home_cn']}"
        else:
            # 浠?margin+total 鎺ㄧ畻
            t = total if isinstance(total, (int, float)) else 230
            m = margin
            _hs = round((t + m) / 2)
            _as = round((t - m) / 2)
            score_s = f"棰勬祴姣斿垎 {x['away_cn']} {_as} : {_hs} {x['home_cn']}"
        margin_s = f"棰勬祴璁╁垎 {x['away_cn']}{'璧? if margin < 0 else '杈?} {abs(margin):.1f} 鍒?

        # ---- 缁村害3: 淇″績 ----
        conf = x.get("confidence")
        sd_dyn = x.get("sd_dynamic")
        if conf == "楂?:
            conf_s = f"淇″績 楂橈紙蟽={sd_dyn or 11:.0f}锛屽ぇ鍒嗗樊鏂瑰悜鏄庣‘锛?
        elif conf == "涓?:
            conf_s = f"淇″績 涓紙蟽={sd_dyn or 13:.0f}锛屾柟鍚戣緝鏄庣‘锛?
        elif conf == "浣?:
            conf_s = f"淇″績 浣庯紙蟽={sd_dyn or 16:.0f}锛屽潎鍔垮満鏂瑰悜妯＄硦锛?
        else:
            abs_m = abs(margin)
            if abs_m >= 10:
                conf_s = f"淇″績 楂橈紙蟽=11锛屽ぇ鍒嗗樊鏂瑰悜鏄庣‘锛?
            elif abs_m >= 5:
                conf_s = f"淇″績 涓紙蟽=13锛屾柟鍚戣緝鏄庣‘锛?
            else:
                conf_s = f"淇″績 浣庯紙蟽=16锛屽潎鍔垮満鏂瑰悜妯＄硦锛?

        # ---- 缁村害4: 澶氭簮鍏辫瘑 ----
        fused = x.get("fused_prob")
        if fused:
            fp = fused["fused"]
            srcs = fused.get("sources", {})
            ws = fused.get("weights", {})
            src_names = {"jc": "绔炲僵", "dk": "DK", "poly": "棰勬祴甯傚満"}
            src_parts = [f"{src_names.get(k,k)} {v:.0%}" for k, v in srcs.items()]
            w_parts = [f"{src_names.get(k,k)} {v:.0%}" for k, v in ws.items()]
            consensus = "鍏辫瘑" if len(srcs) >= 2 else "鍗曟簮"
            # 涓夋簮鏂瑰悜涓€鑷存€?
            if len(srcs) >= 2:
                dirs = [v >= 0.5 for v in srcs.values()]
                if len(set(dirs)) == 1:
                    consensus = "涓夋簮鍚屽悜锛堝己鍏辫瘑锛? if len(srcs) == 3 else "鍙屾簮鍚屽悜"
                else:
                    consensus = "婧愰棿鍒嗘锛堣皑鎱庯級"
            fused_s = f"澶氭簮鍏辫瘑 {consensus}锛堣瀺鍚堜富鑳?{fp:.0%}锝渰' '.join(src_parts)}锝滄潈閲?{' '.join(w_parts)}锛?
        else:
            fused_s = "澶氭簮鍏辫瘑 寰呮帴鍏ワ紙涓嬫鍏ヨ处濉厖锛?

        # ---- 姹囨€昏緭鍑?----
        L.append(f'**{x["num"]} {x["away_cn"]} @ {x["home_cn"]}**锛堝紑鐞?{x["time"]}锛?)
        L.append(f'- 銆愭柟鍚戙€憑direction}')
        L.append(f'- 銆愬箙搴︺€憑margin_s}锝渰score_s}')
        L.append(f'- 銆愪俊蹇冦€憑conf_s}')
        L.append(f'- 銆愬婧愬叡璇嗐€憑fused_s}')
        # 琛ュ厖淇℃伅
        h2hw, h2hd = x["h2h"]
        L.append(f'- 杩戝喌锛歿x["away_en"]} {x["away_rec"]}锛泏x["home_en"]} {x["home_rec"]}')
        L.append(f'- 杩戜袱瀛ｄ氦鎵嬶細{x["away_en"]} {h2hw[0]} 鑳?- {x["home_en"]} {h2hw[1]} 鑳?
                 + (f"锛堟渶杩戯細{'锛?.join(h2hd)}锛? if h2hd else ""))
        L.append(f'- 浼ゅ仠/璧涚▼锛歿x["inj_txt"]}')
        if x.get("roster_txt"):
            L.append(f'- {x["roster_txt"]}')
        # 鐩樺彛 + 绾跨Щ
        line_s = f'璁╁垎绾?{x["home_cn"]} {"-" if x["line_home"] < 0 else "+"}{abs(x["line_home"])}锛? \
            if x["line_home"] is not None else ""
        move_s = ""
        if x.get("dk_open") is not None and x.get("dk_cur") is not None:
            dmv = x["dk_cur"] - x["dk_open"]
            if abs(dmv) >= 0.5:
                direction_m = "绾垮悜涓婚槦绉诲姩" if dmv < 0 else "绾垮悜瀹㈤槦绉诲姩"
                move_s = f'锛汥K 寮€鐩?{x["dk_open"]:+.1f} 鈫?褰撳墠 {x["dk_cur"]:+.1f}锛坽direction_m}锛?
            else:
                move_s = f'锛汥K 寮€鐩?{x["dk_open"]:+.1f} 鈫?褰撳墠 {x["dk_cur"]:+.1f}锛堟棤鏄庢樉绉诲姩锛?
        tot_s = f'棰勮鎬诲垎 {x["total"]}' if x.get("total") else ""
        L.append(f'- 鐩樺彛锛歿line_s}{tot_s}{move_s}')
        # 瀹氫环鍒嗘
        div_txt = ""
        if x["div"] is not None:
            if x["div"] <= -3:
                div_txt = f"妯″瀷姣旀満鏋勬洿鐪嬪ソ{x['away_cn']} {abs(x['div']):.1f} 鍒嗭紙鐪嬩綆鐑棬锛屽己淇″彿锛?
            elif x["div"] >= 3:
                div_txt = f"妯″瀷姣旀満鏋勬洿鐪嬪ソ{x['home_cn']} {abs(x['div']):.1f} 鍒嗭紙鐪嬮珮鏂瑰悜锛?
            else:
                div_txt = "妯″瀷涓庢満鏋勫畾浠峰熀鏈竴鑷?
        if div_txt:
            L.append(f'- 瀹氫环锛歿div_txt}')
        L.append("")

    # ---- 鈶 鍒嗘睜鍙拌处锛堢敎鐐瑰尯/閫嗚鍖?璁╁垎delta/鐩樺彛姣斿锛?
    try:
        from nba_pool_ledger import brief_lines as _pool_brief
        _pool_lines = _pool_brief(bt)
        if _pool_lines and _pool_lines != ["銆愪粖鏃ャ€戝彴璐︾┖"]:
            L.append("## 鈶 鍒嗘睜鍙拌处锛堝洓鏉¤鍒欙級\n")
            L.append("瑙勫垯锛氳儨璐?鐢滅偣浼樺厛+鎺掗櫎diff>10pp锝滆鍒?delta鈭圼1.5,4.5]锝滈€嗚=鍙璐︼綔鍙嶅悜=涓嶇敤\n")
            for ln in _pool_lines:
                L.append(ln)
            L.append("")
    except Exception:
        pass

    # ---- 鈶?鏈€缁堟帹鑽愶紙2026-11-07 鐢ㄦ埛瀹氱: 涓诲姏+閰嶆枡缁勫悎缁撴瀯锛?
    # 瑙勫垯鍥涙潯: 鈶犫瓙猸愨瓙=涓诲姏鑵?鏍稿績鐩堝埄鑵? 鈶♀瓙鍦轰粎鍙綔涓插叧閰嶆枡鑵夸笖鏂瑰悜鑳滅巼鈮?5%
    #          鈶㈠ぇ鍒嗗樊猸?棰勬祴鍒嗗樊鈮?0)璁╁垎鑵胯鐩栤墺58%鍙窡 鈶ｂ瓙鐙耽鍗曟敞涓€寰嬩笉鎺?缁撴瀯鎬ц礋鏈熸湜)
    L.append("## 鈶?浠婃棩鏈€缁堟帹鑽怽n")
    # 浠峰€兼棩鍒ゅ畾 (2026-10-29 鐩堝埄瀵煎悜): 鏃犱环鍊间俊鍙锋棩鏄庣‘闄嶇骇, 瀹佺己姣嬫互
    # 鍒ゅ畾閫昏緫缁熶竴璧?nba_gate_core.value_signal (鍗曚竴浜嬪疄婧? 涓庨棬绂?鍥炴祴鍚屽彛寰?
    val_bits = [f"{x['num']}{value_signal(x)}" for x in rows_analyzed if value_signal(x)]
    if val_bits:
        L.append(f"**浠峰€兼棩鍒ゅ畾**锛歿len(val_bits)} 鍦轰环鍊间俊鍙凤紙{'銆?.join(val_bits)}锛夛紝鎸夋甯稿己搴﹀弬鑰冩帹鑽愩€俓n")
    else:
        L.append("**浠峰€兼棩鍒ゅ畾**锛氭棤 鈮?pp 鍒嗘銆佹棤鐪嬩綆淇″彿 鈥斺€?**娓呮贰鏃?*锛屼互涓嬬粍鍚堜粎渚涚粨鏋勫弬鑰冿紝"
                  "**涓嶅缓璁窡鍗?*锛堝畞缂烘瘚婊ユ槸鐩堝埄绾緥锛屼笅娉ㄥ墠浠?NBA浠峰€奸棬绂?bat 瑁佸喅涓哄噯锛夈€俓n")
    pool = sorted(rows_analyzed, key=star_sort_key)

    def leg_odds(x):
        return (x["odds_home"] if x["p_home"] > 0.5 else x["odds_away"]) or 1.75

    def leg_p(x):
        return x["p_home"] if x["p_home"] > 0.5 else 1 - x["p_home"]

    def ev_pick(x):
        """EV = 鏍″噯鍙ｅ緞姒傜巼脳璧旂巼: 姒傜巼缁?calib_ml P 鏄犲皠 (2026-11-10 瑙ｅ皝鏍″噯)
        璁╁垎鑵胯鐩栨鐜囦笉鍙楀奖鍝?(宸茬敱 蟽=14 鏍″噯鑹ソ); 灞曠ず鐢ㄥ懡涓鐜?eff_p 淇濇寔鍘熷彛寰?""
        return ev_pure(calib_ml(leg_p(x)), leg_odds(x))

    def eff_p(x):
        """鍛戒腑鍙ｅ緞姒傜巼: 鐪嬮珮鏂瑰悜鎸夊洖娴嬪彲闈犳€ф墦鎶?""
        return leg_p(x) * (0.75 if x["sig"] == "fade_home" else 1.0)

    def leg(x):
        if x["p_home"] > 0.5:
            return f'{x["home_cn"]}鑳?, (x["odds_home"] or 1.75), x["p_home"]
        return f'{x["away_cn"]}鑳?, (x["odds_away"] or 1.75), 1 - x["p_home"]

    def leg_tier(x):
        """2026-11-07 缁勫悎缁撴瀯鍒嗗眰: 猸愨瓙猸愪富鍔?/ 澶у垎宸瓙 / 鍙傝€?""
        if x["stars"] == "猸愨瓙猸?:
            return "猸愨瓙猸愪富鍔?
        if x["stars"] == "猸? and abs(x["margin"]) >= 10 and (x.get("cov_adj") or 0) >= 0.58:
            return "澶у垎宸瓙"
        return "鍙傝€?

    L.append("**璁╁垎涓?*锛堜富鎴樺満锛氳鍒嗙洏 1.75~1.90 淇濇湰闇€ 57~59% 瑕嗙洊锛屾ā鍨?fade 瀛愰泦涓庨棬绂佹斁琛岃吙闀挎湡璺戣耽姝ょ嚎锛涚嫭璧㈢儹闂ㄦ按浣嶈繃楂樺彧浣滆緟鍔╋級\n")

    def sp_leg(x):
        if x["line_home"] is None or x["cov_adj"] is None:
            return None
        lv = abs(x["line_home"])
        if x["cov_home"] >= x["cov_away"]:      # 璁╁垎涓昏儨
            sign = "-" if x["line_home"] < 0 else "+"
            return f'{x["home_cn"]} {sign}{lv}', x["cov_adj"], x.get("num"), "home", x
        sign = "+" if x["line_home"] < 0 else "-"   # 璁╁垎瀹㈣儨锛氬闃熶负璁╁垎鏂规椂鏄剧ず -
        return f'{x["away_cn"]} {sign}{lv}', x["cov_adj"], x.get("num"), "away", x

    spread_pool = sorted((t for t in (sp_leg(x) for x in rows_analyzed) if t),
                          key=lambda t: -t[1])
    star_combo = None      # 2026-11-10: 鈶よ妭鎶曡祫鏀剁泭鐨勪粖鏃ユ敞鍗?(鏈姤鍛娾瓙涓?
    for i, (txt, cov, _n, _s, x) in enumerate(spread_pool[:4]):
        L.append(f'- 鑵縶i+1}锛歿txt} 瑕嗙洊 ~{cov:.0%}銆恵leg_tier(x)}銆?)
    L.append("> 鍒嗗眰锛氣瓙猸愨瓙涓诲姏=鏍稿績鐩堝埄鑵匡紱澶у垎宸瓙=棰勬祴鍒嗗樊鈮?0 鐨勨瓙鍦猴紙瀹炵洏 13/13锛変笖瑕嗙洊鈮?8%锛?
              "鍙傝€?浠呭睍绀轰笉寤鸿璺熴€俓n")
    if len(spread_pool) >= 2:
        (ta, ca, na, sa, _xa), (tb, cb, nb, sb, _xb) = spread_pool[0], spread_pool[1]
        # 2026-11-07: 缁勫悎璧旂巼鐢ㄧ珵褰╄鍒嗗疄浠?(鏈紑鍞€€鍥?1.75 鍋囪; EV 鍚屽彛寰?
        oa = _jc_leg_odds(na, sa)
        ob = _jc_leg_odds(nb, sb)
        star_combo = {"legs": f"{ta} + {tb}", "oa": oa, "ob": ob,
                      "est_a": oa == SPREAD_ODDS_ASSUME, "est_b": ob == SPREAD_ODDS_ASSUME}
        ev_sp = ca * cb * oa * ob
        tag_sp = ("浠婃棩浼樺寲寤鸿" if ev_sp >= EV_LINE_ADMIT else
                  "璐熸湡鏈浡蜂粎缁撴瀯鍙傝€? if ev_sp < EV_LINE_BREAK else "鏈揪鍑嗗叆绾?.05路浠呯粨鏋勫弬鑰?)
        est_a, est_b = oa == SPREAD_ODDS_ASSUME, ob == SPREAD_ODDS_ASSUME
        if est_a and est_b:
            odds_note = f'璁╁垎璧旂巼鎸?{SPREAD_ODDS_ASSUME} 淇濆畧鍋囪锛堢帺娉曟湭寮€鍞紝寮€鍞悗浠ュ疄浠蜂负鍑嗭級'
        else:
            odds_note = '绔炲僵璁╁垎瀹炰环 %s%.2f / %s%.2f' % (
                '鑵?浼扮畻' if est_a else '鑵? ', oa, '鑵?浼扮畻' if est_b else '鑵? ', ob)
        L.append(f'\n**猸?閲嶇偣璁╁垎缁勫悎涓诧紙{tag_sp}锛?*锛歿ta} + {tb} '
                  f'鈮?**{oa * ob:.2f} 鍊?*锛坽odds_note}锛夛紝'
                  f'瑕嗙洊 ~{ca * cb:.0%}锛孍V鈮坽ev_sp:.2f}')
    L.append("")

    L.append("**鐙耽涓?*锛堜富鍔?閰嶆枡缁撴瀯锛氭瘡涓茶嚦灏?1 涓瓙猸愨瓙涓诲姏鑵匡紱猸愬満浠呬綔閰嶆枡鑵夸笖鏂瑰悜鑳滅巼鈮?5%锛?
              "鏁翠覆 EV鈮?.05 鎵嶅彲璺燂紱**猸愮嫭璧㈠崟娉ㄤ竴寰嬩笉鎺?*鈥斺€?0% 鍛戒腑脳绾?1.30 鍧囦环鈮堜繚鏈紝缁撴瀯鎬ц礋鏈熸湜锛?
              "EV 鐢ㄦ牎鍑嗘鐜囷紙P 鏄犲皠 99 鍦哄垎妗讹級锛屸€滃懡涓€濅粛涓烘ā鍨嬪師鍙ｅ緞锛塡n")
    # 鍗氬喎鑵? 妯″瀷缈诲悜鍐烽棬鏂?馃幉)鎴栭樀钀ュ弽杞殑鏈€澶у垎姝у満
    others_all = rows_analyzed
    mkt_flip = [x for x in others_all if (x["p_home"] >= 0.5) != (x["p_fair_home"] >= 0.5)]
    gamble = next((x for x in others_all if x["stars"] == "馃幉"), None) or (
        max(mkt_flip, key=lambda x: abs(x["edge"]), default=None))
    # 鍙潬鑵挎睜: 瀹氫环涓€鑷?鐪嬩綆鏂瑰悜, 鎺掗櫎鐪嬮珮涓庡崥鍐?
    # 2026-11-07 閰嶆枡鑵垮噯鍏? 猸愬満椤绘柟鍚戣儨鐜団墺75% (65-75% 妗ｅ疄鐩樹粎 64%, 浣庝簬璁╁垎淇濇湰绾?
    reliable = [x for x in pool if x["sig"] in ("neutral", "fade")
                and x["stars"] != "馃幉" and leg_odds(x) >= 1.20
                and (x["stars"] != "猸? or leg_p(x) >= 0.75)]
    main_legs = [x for x in reliable if x["stars"] == "猸愨瓙猸?]
    combos = []
    seen_pairs = set()
    if main_legs:
        # 绋冲仴: 姒傜巼鏈€楂樹富鍔涜吙 + 姒傜巼鏈€楂樼殑鍚堟牸閰嶆枡/娆′富鍔涜吙
        m_p = max(main_legs, key=leg_p)
        partners_p = [x for x in reliable if x is not m_p]
        if partners_p:
            f_p = max(partners_p, key=leg_p)
            combos.append(("绋冲仴", m_p, f_p))
            seen_pairs.add((m_p["num"], f_p["num"]))
        # 杩涘彇: EV 鏈€楂樹富鍔涜吙 + EV 鏈€楂樼殑鍚堟牸閰嶆枡/娆′富鍔涜吙
        m_e = max(main_legs, key=ev_pick)
        partners_e = [x for x in reliable if x is not m_e]
        if partners_e:
            f_e = max(partners_e, key=ev_pick)
            if (m_e["num"], f_e["num"]) not in seen_pairs:
                combos.append(("杩涘彇", m_e, f_e))
    elif reliable:
        L.append("- 浠婃棩鏃犫瓙猸愨瓙涓诲姏鑵匡細鐙耽涓叉寜瑙勫垯涓嶅嚭锛堝畞缂烘瘚婊ワ紝鐩堝埄鑵跨湅璁╁垎涓绘垬鍦猴級銆俓n")
    if gamble is not None:
        g_pool = main_legs or reliable
        if g_pool:
            g = max(g_pool, key=ev_pick)
            if gamble is not g:
                combos.append(("鍗氬喎", gamble, g))
    for tag, a, b in combos:
        la, oa_, _ = leg(a)
        lb, ob, _ = leg(b)
        note_bits = []
        for x, l in ((a, la), (b, lb)):
            if x["sig"] == "fade_home":
                note_bits.append("%s涓虹湅楂樻柟鍚? % l)
        note = ("锛?s锛屾妸鎻℃墦鎶橈級" % "銆?.join(note_bits)) if note_bits else ""
        ev_c = ev_pick(a) * ev_pick(b)
        ev_tag_s = ev_tag(ev_c)
        role_a = "涓诲姏" if a["stars"] == "猸愨瓙猸? else "閰嶆枡"
        role_b = "涓诲姏" if b["stars"] == "猸愨瓙猸? else "閰嶆枡"
        L.append(f'- {tag}锛歿la}锛坽role_a}锛? {lb}锛坽role_b}锛? **{oa_ * ob:.2f}**'
                  f'锛堝懡涓?~{eff_p(a) * eff_p(b):.0%}锛屼覆鍏矱V {ev_c:.2f}{ev_tag_s}锛墈note}')
    L.append("")

    L.append("> 鍗曞満 蟽鈮?4 鍒嗭紱浠呬緵鐮旂┒鍙傝€冿紝涓嶆瀯鎴愭姇娉ㄥ缓璁€俓n")

    # ---- 鈶?杩涘寲绠€鎶?
    if evo_text:
        L.append("## 鈶?杩涘寲绠€鎶ワ紙鑷姩缁熻锛塡n")
        L.append(evo_text)

    # ---- 鈶?鎶曡祫鏀剁泭杩借釜 (2026-11-10 鐢ㄦ埛闇€姹? 绠€鎶ュ惈鎶曡祫鏀剁泭妯″潡)
    L.extend(_invest_md(date_et, star_combo))
    return "\n".join(L)


def _invest_md(date_et, star_combo):
    """鈶?鎶曡祫鏀剁泭杩借釜: 绔炲僵猸愪覆 100 鍏冩ā鎷熺殑姣忔棩娉ㄥ崟+绱鍙ｅ緞銆?
    鏁版嵁婧?绔炲僵100鍏冭拷韪?md (nba_jc_track 骞傜瓑鐢熸垚, 缁撶畻璧板彴璐?鍗曚竴浜嬪疄婧?;
    浠婃棩娉ㄥ崟鑻ラ璺戞湭鍏ヨ拷韪〃, 鐢ㄦ湰鎶ュ憡猸愪覆琛ヤ竴琛屽緟缁撶畻; 绌轰粨鏃ュ瀹炴爣娉ㄣ€?""
    ds = date_et.strftime("%m-%d")
    out = ["## 鈶?鎶曡祫鏀剁泭杩借釜锛堢珵褰┾瓙涓?100 鍏冩ā鎷燂級\n",
           "> 鍙ｅ緞锛氭瘡鏃ュ彇绠€鎶モ瓙閲嶇偣璁╁垎缁勫悎涓叉ā鎷?100 鍏冧笅娉紙绔炲僵瀹炰环锛屽甫 * 涓烘湭寮€鍞及绠楋級锛?
           "缁撶畻=鍙拌处瀹為檯鍒嗗樊 vs 璁╁垎绾匡紝浠讳竴鑵垮け璐ユ暣涓插け璐ワ紱绌轰粨鏃ヤ笉涓嬫敞銆傚畬鏁磋吙鏄庣粏瑙?绔炲僵100鍏冭拷韪?md銆俓n"]
    try:
        with open(JT_TRACK_MD, "r", encoding="utf-8") as f:
            txt = f.read()
        # 鍙彇銆屾瘡鏃ユ敞鍗曘€嶈妭 (鑵挎槑缁嗚妭鍚屾牸寮忚浼氳鍏?, 鏃犺妭鏍囬鏃堕€€鍥炲叏鏂?
        seg = txt
        if "## 姣忔棩娉ㄥ崟" in txt and "## 鑵挎槑缁? in txt:
            seg = txt[txt.index("## 姣忔棩娉ㄥ崟"):txt.index("## 鑵挎槑缁?)]
        rows = [ln for ln in seg.split("\n") if re.match(r"^\|\s*\d{2}-\d{2}\s*\|", ln)]
        sum_line = next((ln for ln in txt.split("\n") if "绱锛堜粎宸茬粨绠楁敞鍗曪級" in ln), None)
    except Exception:
        return out + ["杩借釜鏁版嵁鏆備笉鍙敤锛堥娆¤繍琛屾垨鏂囦欢缂哄け锛夈€俓n"]
    # 浠婃棩琛? 棣栬窇鏃惰拷韪〃杩樻病鏈?鈫?鐢ㄦ湰鎶ュ憡猸愪覆琛ュ緟缁撶畻琛?
    if not any(re.match(r"^\|\s*" + re.escape(ds) + r"\s*\|", ln) for ln in rows):
        if star_combo:
            oa_s = "%.2f%s" % (star_combo["oa"], "*" if star_combo["est_a"] else "")
            ob_s = "%.2f%s" % (star_combo["ob"], "*" if star_combo["est_b"] else "")
            rows.append(f"| {ds} | 鏈増 | {star_combo['legs']} | {oa_s} | {ob_s} | "
                        f"{star_combo['oa'] * star_combo['ob']:.2f} | 寰呯粨绠?| 鈥?|")
        else:
            rows.append(f"| {ds} | 鏈増 | 鈥旂┖浠?鏃犳帹鑽?| 鈥?| 鈥?| 鈥?| 绌轰粨 | 0.0 |")
    out.append("| 缇庝笢鏃ユ湡 | 鐗堟湰 | 閲嶇偣涓?| 鑵? | 鑵? | 缁勫悎璧旂巼 | 缁撴灉 | 褰撴棩鐩堜簭 |")
    out.append("|---|---|---|---|---|---|---|---|")
    out.extend(rows)
    out.append("")
    if sum_line:
        out.append(sum_line)
        out.append("")
    return out


# ---------------------------------------------------------------- 缃戦〉鐗堢畝鎶ユ覆鏌?(2026-11-10 鏂板)
# 璁捐绾緥: md 绠€鎶ユ槸鍞竴浜嬪疄婧? HTML 鍙槸娓叉煋灞?(瑙ｆ瀽鑷鍥哄畾缁撴瀯鐨?md, 涓嶅緱寮曞叆绗簩濂楁暟鎹彛寰?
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
li:before{content:"鈻?;color:var(--dim);position:absolute;left:18px}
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
    """md 琛屽唴鍏冪礌 鈫?HTML: 绮椾綋 / EV 鍊间笂鑹?/ 鏄熺骇寰界珷 / 淇″彿鏍囩"""
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    # EV 鍊兼寜杈炬爣绾夸笂鑹?(涓?nba_gate_core 鍑嗗叆绾夸竴鑷? 鈮?.05 缁?/ 1.0-1.05 閲?/ <1.0 绾?
    def _ev(m):
        try:
            v = float(m.group(2))
            cls = "ev-g" if v >= EV_LINE_ADMIT else ("ev-o" if v >= EV_LINE_BREAK else "ev-r")
            return f'<span class="{cls}">{m.group(1)}{m.group(2)}</span>'
        except ValueError:
            return m.group(0)
    s = re.sub(r"(EV[鈮?]|涓插叧EV )(0\.\d+|1\.\d+)", _ev, s)
    # 鏄熺骇寰界珷 (鍏堥暱鍚庣煭, 闃?猸愨瓙 鎶㈠厛鍖归厤)
    s = s.replace("猸愨瓙猸?, '<span class="s3">猸愨瓙猸?/span>')
    s = s.replace("猸愨瓙", '<span class="s2">猸愨瓙</span>')
    s = re.sub(r"猸??!<)", '<span class="s1">猸?/span>', s)
    # 淇″彿/瑁佸喅鏍囩
    s = s.replace("鐪嬩綆淇″彿", '<span class="tag tag-fade">鐪嬩綆淇″彿</span>')
    s = s.replace("鐪嬩綆淇″彿銆?, '<span class="tag tag-fade">鐪嬩綆淇″彿</span>銆?).replace("銆佺湅浣庝俊鍙?, "銆?span class=\"tag tag-fade\">鐪嬩綆淇″彿</span>")
    s = s.replace("浠峰€间俊鍙?, '<span class="tag tag-up">浠峰€间俊鍙?/span>')
    s = s.replace("馃幉", '<span class="tag">馃幉鍗氬喎</span>')
    # 鎶曡祫鏀剁泭妯″潡閰嶈壊 (2026-11-10): 缁撴灉寰界珷 + 鐩堜簭/ROI 鏁板€煎垎鑹?
    s = s.replace("鉁?, '<span class="st-w">鉁?/span>')
    s = s.replace("鉁?, '<span class="st-l">鉁?/span>')
    s = s.replace("寰呯粨绠?, '<span class="st-p">寰呯粨绠?/span>')
    s = re.sub(r"(鐩堜簭|ROI)\s*<strong>([+锛媆-锛峕?)([\d.]+)\s*(鍏億%)\s*</strong>",
               lambda m: '%s <strong class="%s">%s%s%s</strong>' % (
                   m.group(1),
                   "pl-pos" if m.group(2) not in ("-", "锛?) else "pl-neg",
                   m.group(2) or "+", m.group(3), m.group(4)), s)
    return s


def _duo_color(s):
    """瀹?涓诲弻鏁版嵁鍒嗚壊: 鍗曞厓鏍煎惈 'X% / Y%' 鎴?'X.XX / X.XX' 妯″紡鏃? 瀹?钃?涓?姗欍€?
    闃熷悕宓屽湪鏁板瓧鏃佷篃鍏煎 (濡?'鍑皵鐗逛汉52% / 76浜?8%')銆傞潪鍙屾暟鎹崟鍏冩牸杩斿洖 None銆?""
    m = re.match(r"^(.*?)(\d+(?:\.\d+)?%)(\s*/\s*)(.+?)(\d+(?:\.\d+)?%)(.*)$", s)
    if m:
        return (f'{m.group(1)}<span class="c-a">{m.group(2)}</span>{m.group(3)}'
                f'<span class="c-h">{m.group(4)}{m.group(5)}</span>{m.group(6)}')
    m = re.match(r"^(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)$", s)
    if m:
        return f'<span class="c-a">{m.group(1)}</span> / <span class="c-h">{m.group(2)}</span>'
    return None


def _html_table(rows):
    """md 琛ㄦ牸鍧?鈫?HTML (绗?1 琛岃〃澶? 绗?2 琛屽垎闅旇烦杩?"""
    out = ["<table>"]
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    if cells:
        out.append("<tr>" + "".join(f"<th>{_html_inline(c)}</th>" for c in cells[0]) + "</tr>")
    for r in cells[2:]:
        tds = []
        for c in r:
            # 鏁板€肩被鍗曞厓鏍?(浠ユ暟瀛?%寮€澶? 鍙冲榻?+ 琛ㄦ牸鏁板瓧瀛椾綋; 鍙屾暟鎹崟鍏冩牸瀹富鍒嗚壊;
            # 绾甫绗﹀彿鏁板€?(褰撴棩鐩堜簭鍒? 姝ｇ豢璐熺孩 (2026-11-10 鈶よ妭)
            cls = ' class="num"' if re.match(r"^[\d+\-卤~鈮?/[].", c) else ""
            if re.match(r"^[+锛媇[\d.]+$", c.strip()):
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
    """娣辫壊鏁版嵁椋庣綉椤电増绠€鎶? 瑙ｆ瀽鑷 md 鍥哄畾缁撴瀯 (h1/h2/琛ㄦ牸/鍒楄〃/寮曠敤/娈佃惤)銆?
    鎸変簩绾ф爣棰樺垎鍖哄潡鍗＄墖; 鏁版嵁浠嶆潵鑷?md 鍗曚竴浜嬪疄婧愩€?""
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
            body.append(f"<h1>{_html_inline(ln[2:])}<small>鏁版嵁婧? 妯″瀷+ESPN+500缃戠珵褰?路 缃戦〉鐗堜粎娓叉煋, 鍙ｅ緞浠ユ枃鏈増涓哄噯</small></h1>"
                        "<div class='legend'>"
                        "<span><span class='dot dot-a'></span>钃濊壊=瀹㈤槦鏁版嵁</span>"
                        "<span><span class='dot dot-h'></span>姗欒壊=涓婚槦鏁版嵁</span>"
                        "<span><span class='dot dot-g'></span>猸愭槦绾ц秺楂樿秺鍙潬</span>"
                        "<span><span class='dot dot-e'></span>EV鈮?.05 杈炬爣鍙窡</span>"
                        "<span><span class='dot' style='background:var(--red)'></span>绾㈣壊=璐熸湡鏈涘嬁璺?/span>"
                        "</div>")
        elif ln.startswith("> "):
            buf.append(f"<blockquote>{_html_inline(ln[2:])}</blockquote>")
        elif ln.startswith("- "):
            txt = _html_inline(ln[2:])
            hi = ("涓诲姏" in ln) or ("EV" in ln and "鈿狅笍" not in ln)
            buf.append(f'<li class="{"hi" if hi else ""}">{txt}</li>')
        elif ln.startswith("**") and ln.rstrip().endswith("**") and "锛? in ln:
            buf.append(f"<h3>{_html_inline(ln)}</h3>")
        elif ln.strip():
            buf.append(f"<p>{_html_inline(ln)}</p>")
        i += 1
    flush()
    if section_open:
        body.append("</section>")
    return ("<!DOCTYPE html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>NBA 绔炲僵棰勬祴绠€鎶?/title><style>" + _HTML_CSS + "</style></head>"
            "<body><div class=\"wrap\">" + "".join(body) +
            "<div class='foot'>棰勬祴浠呬緵鐮旂┒鍙傝€冿紝涓嶆瀯鎴愭姇娉ㄥ缓璁?路 鏈〉鐢辩畝鎶ユ枃鏈嚜鍔ㄦ覆鏌擄紝鍙ｅ緞浠ユ枃鏈増涓哄噯</div>"
            "</div></body></html>")


# ---------------------------------------------------------------- 杩涘寲
def _amer_prob(o):
    """缇庡紡璧旂巼 鈫?鍘熷闅愬惈姒傜巼 (涓ら」鐩樺幓姘村墠)"""
    try:
        o = float(o)
        return abs(o) / (abs(o) + 100.0) if o < 0 else 100.0 / (o + 100.0)
    except (TypeError, ValueError):
        return None


def nba_clv(picks):
    """CLV 杩借釜 (2026-10-29 绉绘鑷冻鐞冮暱鏈熺泩鍒╄矾绾垮浘):
    涓嬫敞鍚庡競鍦虹嚎鏄惁鏈濅笅娉ㄦ柟鍚戠Щ鍔ㄣ€傚彛寰勫垎鐗屽瀷:
    - 鑳滆礋: DK 鐙耽闅愬惈姒傜巼娑ㄥ箙 p_close/p_at - 1 (涓ら」鐩樺綊涓€, 鍏嶆按浣嶅樊姹℃煋)
    - 璁╁垎: DK 璁╁垎绾挎湞涓嬫敞鏂瑰悜绉诲姩鐨勫垎鏁?(涓婚槦娉? at-close; 瀹㈤槦娉? close-at)
    - 澶у皬鍒? 鎬诲垎绾跨Щ鍔?(澶? close-at; 灏? at-close)
    鏁版嵁婧? nba_odds_history.json (14:00 棰勬祴蹇収 + 22:00 涓村満鏀剁洏蹇収涓ょ偣)
    涓轰粈涔堢敤 CLV: 寰埄鍦烘櫙 ROI 缁熻涓婁笉鍙獙璇?(闇€瑕佹暟鍗冩敞), CLV 30-50 娉ㄥ嵆鍙?
    楠岃瘉鐪?edge, 蹇嚑鍗佸€?鈥?鏄敮涓€鍙煭鏈熷垽鍐崇殑鎸囨爣"""
    oh = load_json(ODDS_HISTORY, [])
    idx = {}
    EN2CN = {v: k for k, v in CN2EN.items()}   # pick_desc 涓轰腑鏂囬槦鍚? 鍙拌处 home/away 涓鸿嫳鏂?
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
        if pd_ == "鑳滆礋":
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
        elif pd_ == "璁╁垎":
            try:
                b_sp, a_sp = float(b.get("spread")), float(a.get("spread"))
            except (TypeError, ValueError):
                continue
            if home_hit:
                out["spread"].append(b_sp - a_sp)   # 涓婚槦娉? 绾垮彉娣?鏇磋礋)=甯傚満鏈濇垜浠Щ鍔?
            elif away_hit:
                out["spread"].append(a_sp - b_sp)
        elif pd_ == "澶у皬鍒?:
            try:
                b_t, a_t = float(b.get("total")), float(a.get("total"))
            except (TypeError, ValueError):
                continue
            if "澶? in desc:
                out["total"].append(a_t - b_t)
            elif "灏? in desc:
                out["total"].append(b_t - a_t)
    return out


def nba_clv_shadow(ledger):
    """褰卞瓙 CLV (2026-11-10 鏂板, 鐢ㄦ埛鎵瑰噯鐨勫姞閫熼獙璇侀」):
    瀵瑰叏閮ㄦ湁鏄熺骇鐨勫満鎸?妯″瀷鏂瑰悜"绠?CLV, 涓嶈姹傚疄闄呰窡娉ㄢ€斺€旈棬绂佺┖浠撴棩澶? 瀹炵洏 CLV 绉疮鎱?
    褰卞瓙鑵跨敤鍚屼竴璧旂巼蹇収瀵? 璁?edge 楠岃瘉鏍锋湰鍑犲懆鍐呯炕鍑犲€嶃€?
    鏂瑰悜鎺ㄥ: 鐙耽鑵?= 妯″瀷 p_home 绔欒皝; 璁╁垎鑵?= 妯″瀷 margin 鐩稿甯傚満绾跨殑瑕嗙洊鏂瑰悜
    (margin > -mkt_spread = 涓婚槦瑕嗙洊娉? else 瀹㈤槦瑕嗙洊娉?銆俻ick 鍦轰篃鍦ㄥ唴, 涓庡疄鐩?CLV 鍒嗗紑缁熻銆?
    鏃?logged/鏃犳槦绾?鏃犲揩鐓х殑鍦鸿嚜鍔ㄨ烦杩囥€?""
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
        # 鐙耽褰卞瓙鑵? 妯″瀷鑳滅巼鏂瑰悜 (DK 鐙耽鍘绘按姒傜巼姣? 涓庡疄鐩樺彛寰勪竴鑷?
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
        # 璁╁垎褰卞瓙鑵? 妯″瀷 margin 鐩稿甯傚満绾跨殑瑕嗙洊鏂瑰悜 (mkt_spread=涓婚槦绾? mkt_margin=-mkt_spread)
        m, ms = e.get("margin"), e.get("mkt_spread")
        if m is not None and ms is not None:
            try:
                b_sp, a_sp = float(b.get("spread")), float(a.get("spread"))
            except (TypeError, ValueError):
                continue
            if m > -ms:
                out["spread"].append(b_sp - a_sp)   # 涓婚槦瑕嗙洊娉? 绾垮彉娣?鏈濇垜浠Щ鍔?
            else:
                out["spread"].append(a_sp - b_sp)
    return out


def wilson_ci(hits, n, z=1.96):
    """Wilson 95% CI for binomial proportion. Returns (low, high) or (None, None).
    鐮旂┒涓ヨ皑鎬ф帴鍏?(2026-12-04): 姣忎釜鍛戒腑鐜囬檮缃俊鍖洪棿, 閬垮厤瑁告暟瀛楄瀵笺€?
    """
    if n <= 0:
        return None, None
    p = hits / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def block_bootstrap_ci(dates, outcomes, block_days=7, reps=1000, seed=42):
    """鏃ユ湡 block bootstrap 95% CI (鍙鐜? seed 鍥哄畾).
    鍚屾棩姣旇禌淇濇寔鍦ㄤ竴璧? 鍧楁寜杩炵画鏃ュ巻澶╁垝鍒? 寰幆鎶芥牱銆?
    鐢ㄤ簬 fade 婊戠獥绛夋椂闂村簭鍒楁寚鏍? 鎹曟崏鑷浉鍏冲鑷寸殑浣庝及涓嶇‘瀹氭€с€?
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
    """鏍″噯 + 淇″彿婊氬姩缁熻锛涜繑鍥?(鍙樻洿璇存槑, md鏂囨湰)锛屽苟鍐?EVO 鏂囦欢"""
    evo = load_json(EVO, {"daily": [], "changes": []})
    scored = [r for r in ledger if r.get("scored")]
    total = len(scored)
    hits = sum(1 for r in scored if r.get("hit"))
    picks = [r for r in scored if r.get("pick")]
    pick_hit = sum(1 for r in picks if r.get("hit"))
    errs = [abs(r.get("err", 0)) for r in scored if r.get("err") is not None]
    avg_err = sum(errs) / len(errs) if errs else 0

    # HF 鏍″噯锛毾?瀹為檯鍊?+ 瑕嗙洊姒傜巼鍒嗘《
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
                               "what": f"蟽 {sigma_now} -> {std_err:.1f}",
                               "reason": f"{n_err} 鍦鸿鍒嗘畫宸牎鍑?})
        change_note = f"鈿狅笍 蟽 宸叉寜 {n_err} 鍦烘牎鍑嗙敱 {sigma_now} 璋冩暣涓?{std_err:.1f}"

    evo["stats"] = {"asof": datetime.now().strftime("%Y-%m-%d %H:%M"), "scored": total,
                    "hit": hits, "rate": round(hits / total, 3) if total else None,
                    "pick_scored": len(picks), "pick_hit": pick_hit,
                    "pick_rate": round(pick_hit / len(picks), 3) if picks else None,
                    "avg_err": round(avg_err, 1), "hf_std": round(std_err, 2), "hf_n": n_err,
                    "buckets": {f"{0.3 + k * 0.1:.0%}-{0.3 + (k + 1) * 0.1:.0%}":
                                f"{v[0]}/{v[1]}" for k, v in sorted(buckets.items())}}
    # 閲岀▼纰戦樁娈靛垽瀹?(2026-10-29 鐩堝埄瀵煎悜): 100/200/400/1000 鍦哄埌鐐硅嚜鍔ㄨ緭鍑轰竴娆?
    # 甯﹀=1.96*sqrt(p(1-p)/n); 涓夌嚎骞剁湅: 鏁翠綋鍛戒腑 + 猸愭帹鑽?+ fade 瀛愰泦
    MILESTONES = {100: "绮楀垽 卤9.5pp", 200: "鍖洪棿闆忓舰 卤6.7pp",
                  400: "鐪熸绋冲畾 卤4.8pp", 1000: "鍏ㄥ缁堝垽 卤3.0pp"}
    evo.setdefault("milestones", {})
    ms_md = []

    # ---- 鍙傛暟鍐荤粨浠?(2026-10-29 绔嬩护, 鐢ㄦ埛鍚屾剰): 妯″瀷鍙傛暟閿佹; 鍘熷畾鑷?2026-11-09 (100 鍦?
    # 鏍瑰洜: 43 鍦?walk-forward 鏃㈡槸璋冨弬闆嗗張鏄獙璇侀泦 (鏍锋湰鍐呰瘉鎹?, 鍞竴骞插噣妫€楠屾槸瀹炵洏鍙拌处;
    # 鍐荤粨鏈熼棿鍙厑璁?鈶燽ug 淇(鐣欐。) 鈶′激鐥呭垎妗ｇ殑鏁版嵁椹卞姩鏍″噯 (鏍″噯鍣ㄦ敀鏍锋湰鑷姩瀛?
    # 2026-11-09 瑙ｅ喕鏃ュ垎鏋愬缓璁?E (鐢ㄦ埛纭): 鍒版湡鏃ュ凡鍒颁絾 100 鍦烘湭杈炬垚 鈫?瀹炶川寤剁画鑷虫弧 100 鍦?
    # 2026-11-10 鐢ㄦ埛鎸囦护瑙ｅ皝: "14 鐐圭殑浠诲姟瀹屾垚鍚庤В灏? 鈥?鍏ㄦ祦绋嬭窇姣?缁撶畻鑷?98 鍦? 308 杩涜涓暀 14:00 缁撶畻)
    #   鑷湰鏃ヨ捣瑙ｉ櫎鍐荤粨绾緥; 鍙傛暟鏍″噯閫氶亾寮€鍚? 浣嗕换浣曞弬鏁板彉鏇翠粛椤荤敤鎴风‘璁ゅ悗鎵嶅姩 (绾緥涓嶅彉)
    FREEZE_OFF = "2026-11-10"      # 瑙ｅ皝鏃? 鐢ㄦ埛鎸囦护 (鍘熷畾 2026-11-09 婊＄櫨瑙ｅ喕, 瀹為檯 98 鍦烘椂鎻愬墠瑙ｅ皝)
    freeze_active = (datetime.now().strftime("%Y-%m-%d") < FREEZE_OFF)
    if freeze_active:
        evo["freeze"] = {"until": "婊?100 鍦猴紙2026-11-09 鐢ㄦ埛纭寤鸿 E 寤剁画锛?,
                         "since": "2026-10-29",
                         "scope": "蟽/位/HCA/鐘舵€佸眰绯绘暟/淇″彿绯绘暟/SD_TOTAL 鍏ㄩ儴閿佹",
                         "allowed": ["bug淇(鐣欐。)", "浼ょ梾鍒嗘。鏁版嵁椹卞姩鏍″噯"]}
        ms_md.append(f'- 馃敀 **鍙傛暟鍐荤粨浠ょ敓鏁堜腑锛堝疄璐ㄥ欢缁嚦婊?100 鍦猴紝2026-11-09 鐢ㄦ埛纭寤鸿 E锛涘綋鍓嶅凡缁撶畻 {total} 鍦猴級**锛?
                     '褰撳墠鎵€鏈夊洖娴嬫暟瀛楋紙fade 76%銆侀棬绂?+49% 绛夛級鍧囧睘鏍锋湰鍐呰瘉鎹紝'
                     '**涓嶅緱鐢ㄤ簬浠讳綍涓嬫敞瑙勬ā鍐崇瓥**锛涙湡闂存ā鍨嬪弬鏁板彧鍏佽 bug 淇涓庝激鐥呭垎妗ｆ牎鍑嗐€?)
    else:
        evo["freeze"] = {"until": "2026-11-09(鍘熷畾婊＄櫨)", "unfrozen": FREEZE_OFF,
                         "since": "2026-10-29",
                         "status": "宸茶В灏侊紙鐢ㄦ埛鎸囦护锛岃В灏佹椂宸茬粨绠?%d 鍦猴級" % total,
                         "scope": "蟽/位/HCA/鐘舵€佸眰绯绘暟/淇″彿绯绘暟/SD_TOTAL 鏍″噯閫氶亾寮€鍚?,
                         "note": "浠讳綍鍙傛暟鍙樻洿浠嶉』鐢ㄦ埛纭鍚庢墠鍔紱婊?100 鍦烘椂 MILESTONES 鑷姩涓夌嚎鍒ゅ畾"}
        ms_md.append(f'- 馃敁 **鍙傛暟鍐荤粨浠ゅ凡瑙ｉ櫎锛?026-11-10 鐢ㄦ埛鎸囦护銆?4 鐐圭殑浠诲姟瀹屾垚鍚庤В灏併€嶏紱瑙ｅ皝鏃跺凡缁撶畻 {total} 鍦猴級**锛?
                     '鍙傛暟鏍″噯閫氶亾寮€鍚€斺€斚?P 瀹炵洏缃俊搴﹀垎妗躲€佷激鐥呭垎妗ｆ牎鍑嗐€佹槦绾х郴鏁颁笌淇″彿妗惰€﹀悎閲嶆瀯鍧囪繘鍏ュ彲鎵ц鐘舵€侊紱'
                     '**浠讳綍鍙傛暟鍙樻洿浠嶉』鐢ㄦ埛纭鍚庢墠鍔?*锛堢邯寰嬩笉鍙橈級锛涙弧 100 鍦烘椂 MILESTONES 鑷姩杈撳嚭涓夌嚎鍒ゅ畾銆?)

    for m, label in sorted(MILESTONES.items()):
        if total >= m and str(m) not in evo["milestones"]:
            rate = hits / total
            band = 1.96 * math.sqrt(max(rate, 0.05) * (1 - rate) / total)
            hi = {100: 0.65, 200: 0.63, 400: 0.62, 1000: 0.60}[m]
            if rate >= hi:
                verdict = "瀹炵洏浼樺娍鎴愮珛锛屾寜鐩堝埄瀵煎悜姝ｅ父杈撳嚭鎺ㄨ崘"
            elif rate >= 0.55:
                verdict = "涓庡競鍦哄熀绾挎棤娉曞尯鍒嗭紝缁х画绉疮銆佸嬁鍔犱粨"
            else:
                verdict = "鍥炴祴绾㈠埄鏈厬鐜帮紝鏀剁缉涓嬫敞銆佸彧淇濈暀閫夋嫨鎬у瓙闆?
            extras = ""
            if picks:
                extras += f"锛屸瓙鎺ㄨ崘 {pick_hit}/{len(picks)}锛坽pick_hit / len(picks):.0%}锛?
            fades = [r for r in scored if r.get("sig") == "fade"]
            if len(fades) >= 5:
                fh = sum(1 for r in fades if r.get("hit"))
                extras += f"锛宖ade瀛愰泦 {fh}/{len(fades)}锛坽fh / len(fades):.0%}锛?
            # 寤鸿 F (2026-11-09 鐢ㄦ埛纭): 100 鍦哄垽瀹氬崟鍒?猸愨瓙 妗?(璇ユ。姝ゅ墠 8/18=44% 鍋忎綆)
            if m == 100:
                _s2 = [r for r in scored if r.get("stars") == "猸愨瓙"]
                if _s2:
                    h2 = sum(1 for r in _s2 if r.get("hit"))
                    extras += f"锛屸瓙猸愭。 {h2}/{len(_s2)}锛坽h2 / len(_s2):.0%}锛屽缓璁?F 鍗曞垪鏍″噯鍒嗘瀽锛?
            # 寤鸿 F (2026-11-09 鐢ㄦ埛纭): 100 鍦哄垽瀹氬崟鍒?猸愨瓙 妗?(璇ユ。姝ゅ墠 8/18=44% 鍋忎綆)
            if m == 100:
                _s2 = [r for r in scored if r.get("stars") == "猸愨瓙"]
                if _s2:
                    h2 = sum(1 for r in _s2 if r.get("hit"))
                    extras += f"锛屸瓙猸愭。 {h2}/{len(_s2)}锛坽h2 / len(_s2):.0%}锛屽缓璁?F 鍗曞垪鏍″噯鍒嗘瀽锛?
            ms_md.append(f'- 馃弫 閲岀▼纰?{m} 鍦猴紙{label}锛夛細鏁翠綋 {hits}/{total}锛坽rate:.0%}锛?
                         f'Wilson 95% CI [{wilson_ci(hits, total)[0]:.1%}鈥搟wilson_ci(hits, total)[1]:.1%}]锛?
                         f'甯﹀ 卤{band * 100:.0f}pp{extras}锛夆啋 {verdict}')
            evo["milestones"][str(m)] = {"date": datetime.now().strftime("%Y-%m-%d"),
                                         "total": total, "hit": hits,
                                         "rate": round(rate, 3), "verdict": verdict}
    md = []
    # 瀹炵洏缃俊搴﹀垎妗?(2026-11-04 澧? 浠呭睍绀?绉疮, 瑙ｅ喕鍚庢寜姝ゅ喅瀹氭槸鍚︽牎鍑?蟽 涓?P 鏄犲皠; 涓嶆敼鍙傛暟)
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
    md.append(f'- 鍙拌处瀹炵洏锛歿total} 鍦?{hits} 鍛戒腑锛坽hits / total:.0%}锛?
              + (f'锛學ilson 95% CI [{wilson_ci(hits, total)[0]:.1%}鈥搟wilson_ci(hits, total)[1]:.1%}]' if total else ''))
    if picks:
        _wl, _wh = wilson_ci(pick_hit, len(picks))
        md.append(f'- 猸愭帹鑽愬崟鐙粺璁★細{pick_hit}/{len(picks)}锛坽pick_hit / len(picks):.0%}锛?
                  + (f'锛學ilson 95% CI [{_wl:.1%}鈥搟_wh:.1%}]' if len(picks) >= 5 else ''))
    md.append(f'- 骞冲潎鍒嗗樊璇樊锛歿avg_err:.1f} 鍒?)
    # 鏄熺骇鍛戒腑鐜囧垎妗?(璧涘悗闂幆: 鏄熺骇闃堝€兼牎鍑嗙殑鏁版嵁鏉ユ簮, n鈮?0/妗?鎵嶆湁鍙傝€冩剰涔?
    star_b = defaultdict(lambda: [0, 0])
    for r in scored:
        if r.get("stars"):
            star_b[r["stars"]][1] += 1
            if r.get("hit"):
                star_b[r["stars"]][0] += 1
    if star_b:
        parts = []
        for k in ["猸愨瓙猸?, "猸愨瓙", "猸?, "馃幉"]:
            if k in star_b:
                h, n = star_b[k]
                parts.append(f"{k}:{h}/{n}锛坽h / n:.0%}锛? if n else f"{k}:0/0")
        md.append('- 鏄熺骇鍛戒腑鍒嗗竷锛堟牎鍑嗘槦绾ч槇鍊肩殑渚濇嵁锛夛細' + "锛?.join(parts))
    # 淇″彿鍏戠幇鐜囨粦绐楃洃鎺?(2026-11-09 瑙ｅ喕鏃ュ垎鏋愬缓璁?B, 鐢ㄦ埛纭): fade 30 鍦烘粦绐?<55% 鍐嶈闄嶆潈
    # 鍙ｅ緞涓?nba_predict.settle_pick_direction 璁╁垎缁撶畻涓€鑷? 涓婚槦瑕嗙洊 = actual_margin > -mkt_spread
    # (鍙拌处 mkt_spread=涓婚槦瑙嗚璁╁垎绾? 璐?涓婚槦璁? push 鎭板钩绾夸繚瀹堣涓嶅厬鐜?
    def _sig_rows(sname):
        rs = [r for r in scored if r.get("sig") == sname
              and r.get("mkt_spread") is not None and r.get("actual_margin") is not None]
        rs.sort(key=lambda r: (r.get("game_date") or "", r.get("away") or "", r.get("home") or ""))
        return rs

    def _sig_hit(r):
        line_margin = -float(r["mkt_spread"])
        if r["actual_margin"] == line_margin:
            return False  # push 鎭板钩绾? fade/鐪嬮珮涓ゆ柟鍚戝悓鍙ｅ緞淇濆畧璁′笉鍏戠幇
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
        _parts = [f"鐪嬩綆 fade {_fs_h}/{_fs_n}锛坽_fs_h / _fs_n:.0%}锛?]
        _fh = _mon.get("fade_home")
        if _fh:
            _parts.append(f"鐪嬮珮 {_fh['hit']}/{_fh['n']}锛坽_fh['rate']:.0%}锛?)
        md.append('- 淇″彿鍏戠幇鐜囩洃鎺э紙瑕嗙洊鍙ｅ緞=涓婚槦瑕嗙洊 actual_margin>-mkt_spread锛屼笌璁╁垎缁撶畻鍚屽彛寰勶紝'
                  '鎭板钩绾胯涓嶅厬鐜帮級锛? + "锛?.join(_parts))
        _win = _sig_rows("fade")[-30:]
        _wn = len(_win)
        _wh = sum(1 for r in _win if _sig_hit(r))
        _wr = _wh / _wn if _wn else 0.0
        _trigger = _wn >= 30 and _wr < 0.55
        _tail = (" 鈿狅笍 <55% 瑙﹀彂棰勮鏉′欢锛氬啀璁檷鏉冿紙椤荤敤鎴风‘璁わ紝鍐荤粨浠ゆ湡闂翠笉鍔ㄧ郴鏁帮級" if _trigger
                 else "锛堚墺55%锛屾湭瑙﹀彂锛? if _wn >= 30 else f"锛堟粦绐?{_wn}/30 鏈弧锛屾湭瑙﹀彂锛?)
        _ci_txt = ""
        if _wn >= 10:
            _bd = [r.get("game_date", "") for r in _win]
            _bo = [1 if _sig_hit(r) else 0 for r in _win]
            _bl, _bh = block_bootstrap_ci(_bd, _bo)
            _ci_txt = f"锛宐lock bootstrap 95% CI [{_bl:.1%}鈥搟_bh:.1%}]"
        md.append(f"- fade 30 鍦烘粦绐楋紙寤鸿 B锛夛細{_wh}/{_wn}锛坽_wr:.0%}锛? + _ci_txt + _tail)
        evo["fade_monitor"] = {"asof": datetime.now().strftime("%Y-%m-%d %H:%M"),
                               "fade": _mon["fade"], "fade_home": _mon.get("fade_home"),
                               "window_n": _wn, "window_hit": _wh,
                               "window_rate": round(_wr, 3), "trigger": _trigger}
        # 姣?10 鍦?fade 鐣欐。涓€娆″揩鐓?(寤鸿 B 鐨勫鐩樿妭濂? 鎸?mile 骞傜瓑, 涓嶉殢姣忔棩閲嶈窇閲嶅杩藉姞)
        _hist = evo.setdefault("fade_monitor_history", [])
        _mile = (_fs_n // 10) * 10
        if _mile >= 10 and not any(h.get("mile") == _mile for h in _hist):
            _hist.append({"date": datetime.now().strftime("%Y-%m-%d"), "mile": _mile,
                          "fade_n": _fs_n, "cum": f"{_fs_h}/{_fs_n}", "window": f"{_wh}/{_wn}"})
    # CLV 杩借釜 (2026-10-29 绉绘鑷冻鐞冮暱鏈熺泩鍒╄矾绾垮浘): 涓嬫敞鍚庡競鍦烘湞涓嬫敞鏂瑰悜绉诲姩骞呭害
    # 姝?= 甯傚満鏈€缁堝悓鎰忔垜浠殑鍒ゆ柇 = 鐪熷疄 edge 鐨勬渶蹇嵎璇佹寚鏍?(30-50 娉ㄥ嵆鍙垽瀹? 姣?ROI 蹇嚑鍗佸€?
    all_picks = [r for r in ledger if r.get("pick")]
    clv = nba_clv(all_picks) if all_picks else None
    clv_snap = None
    if clv:
        parts = []
        n_tot = sum(len(v) for v in clv.values())
        if clv["spread"]:
            avg = sum(clv["spread"]) / len(clv["spread"])
            pos = sum(1 for c in clv["spread"] if c > 0)
            parts.append(f"璁╁垎绾跨Щ {avg:+.2f} 鍒嗭紙n={len(clv['spread'])}, 姝ｅ悜 {pos}/{len(clv['spread'])}锛?)
        if clv["total"]:
            avg = sum(clv["total"]) / len(clv["total"])
            parts.append(f"鎬诲垎绾跨Щ {avg:+.2f} 鍒嗭紙n={len(clv['total'])}锛?)
        if clv["ml"]:
            avg = sum(clv["ml"]) / len(clv["ml"])
            parts.append(f"鐙耽姒傜巼绉?{avg * 100:+.1f}%锛坣={len(clv['ml'])}锛?)
        if parts:
            md.append('- CLV 杩借釜锛堜笅娉ㄥ悗甯傚満鏈濅笅娉ㄦ柟鍚戠Щ鍔紱姝?鏈夌湡瀹?edge 杩硅薄锛夛細' + "锛?.join(parts))
            clv_snap = {"n": n_tot,
                        "spread_avg": round(sum(clv["spread"]) / len(clv["spread"]), 3) if clv["spread"] else None,
                        "total_avg": round(sum(clv["total"]) / len(clv["total"]), 3) if clv["total"] else None,
                        "ml_avg": round(sum(clv["ml"]) / len(clv["ml"]), 4) if clv["ml"] else None}
            if n_tot >= 30:
                sp_avg = clv_snap["spread_avg"] or 0
                ml_avg = clv_snap["ml_avg"] or 0
                if sp_avg > 0.5 or ml_avg > 0.01:
                    md.append('  鉁?CLV 鏄捐憲涓烘锛堣鍒?0.5鍒嗘垨鐙耽>1%锛夆啋 瀛樺湪鐪熷疄 edge 杩硅薄锛孯OI 涓鸿礋涔熷彧鏄柟宸湭鏀舵暃')
                elif sp_avg > 0 or ml_avg > 0:
                    md.append('  鉃?CLV 寮辨 鈫?鏈夎交寰?edge 杩硅薄锛岀户缁Н绱?)
                else:
                    md.append('  鈿狅笍 CLV 闈炴 鈫?鏃犵湡瀹?edge 杩硅薄锛涜嫢瀹炵洏浜︿簭搴旀敹缂╀笅娉紝闄嶇骇鐮旂┒宸ュ叿')
        if clv_snap:
            evo["clv"] = clv_snap
    # 褰卞瓙 CLV (2026-11-10 鏂板): 鍏ㄩ儴猸愬満鎸夋ā鍨嬫柟鍚戠畻, 鍚湭璺熸敞鑵? 鍔犻€?edge 楠岃瘉
    try:
        sh = nba_clv_shadow(ledger)
    except Exception:
        sh = None
    if sh:
        sh_parts = []
        if sh["spread"]:
            sh_parts.append(f"璁╁垎绾跨Щ {sum(sh['spread']) / len(sh['spread']):+.2f} 鍒嗭紙n={len(sh['spread'])}, 姝ｅ悜 {sum(1 for c in sh['spread'] if c > 0)}/{len(sh['spread'])}锛?)
        if sh["ml"]:
            sh_parts.append(f"鐙耽姒傜巼绉?{sum(sh['ml']) / len(sh['ml']) * 100:+.1f}%锛坣={len(sh['ml'])}锛?)
        if sh_parts:
            md.append('- 褰卞瓙 CLV锛堝叏閮ㄢ瓙鍦烘寜妯″瀷鏂瑰悜锛屽惈鏈窡娉ㄨ吙锛沶鈮?0 鍚屾牱缁欎笁妗ｅ垽瀹氾級锛? + "锛?.join(sh_parts))
            evo["clv_shadow"] = {"spread_avg": round(sum(sh["spread"]) / len(sh["spread"]), 3) if sh["spread"] else None,
                                 "ml_avg": round(sum(sh["ml"]) / len(sh["ml"]), 4) if sh["ml"] else None,
                                 "n": sum(len(v) for v in sh.values())}
            # 褰卞瓙鍒ゅ畾 (涓庡疄鐩樺悓闂ㄦ): 璁╁垎>0.5鍒嗘垨鐙耽>1%
            _sp = evo["clv_shadow"]["spread_avg"]
            _ml = evo["clv_shadow"]["ml_avg"]
            _sn = evo["clv_shadow"]["n"]
            if _sn >= 30:
                if (_sp or 0) > 0.5 or (_ml or 0) > 0.01:
                    md.append('  鉁?褰卞瓙 CLV 鏄捐憲涓烘 鈫?妯″瀷鏂瑰悜瀛樺湪鐪熷疄 edge 杩硅薄锛堝惈鏈窡娉ㄨ吙锛?)
                elif (_sp or 0) > 0 or (_ml or 0) > 0:
                    md.append('  鉃?褰卞瓙 CLV 寮辨 鈫?鏈夎交寰?edge 杩硅薄锛岀户缁Н绱?)
                else:
                    md.append('  鈿狅笍 褰卞瓙 CLV 闈炴 鈫?妯″瀷鏂瑰悜鏃?edge 杩硅薄锛屾敹缂╀笅娉ㄨ寖鍥?)
    # BPI 瀵圭収鍒嗘《 (2026-11-10 鏂板): 妯″瀷涓?ESPN BPI 鍚屽悜/鐩稿乏鏃跺悇鑷疄闄呭懡涓?
    # bpi_home 鐢辩畝鎶ョ敓鎴愭椂鍐欏洖鍙拌处 (11-10 璧风Н绱? 鍘嗗彶鍦烘棤姝ゆ暟鎹?; n鈮?0 鍚庤鍐?BPI 鍗囩骇鎴栦繚鎸佸鐓?
    bp = [r for r in scored if r.get("bpi_home") is not None and r.get("actual_margin") is not None]
    if len(bp) >= 5:
        agree = [r for r in bp if (r["bpi_home"] >= 50) == (r["p_home"] >= 50)]
        disagree = [r for r in bp if (r["bpi_home"] >= 50) != (r["p_home"] >= 50)]
        _bh = lambda rs: sum(1 for r in rs if (r["bpi_home"] >= 50) == (r["actual_margin"] > 0))
        _mh = lambda rs: sum(1 for r in rs if r.get("hit"))
        md.append(f'- BPI 瀵圭収鍒嗘《锛?1-10 璧风Н绱級锛氭ā鍨嬩笌 BPI 鍚屽悜 {len(agree)} 鍦猴紙妯″瀷鍛戒腑 {_mh(agree)}/{len(agree)}锛夛紝'
                  f'鐩稿乏 {len(disagree)} 鍦猴紙妯″瀷瀵?{_mh(disagree)}/{len(disagree)}銆丅PI 瀵?{_bh(disagree)}/{len(disagree)}锛?)
        evo["bpi_buckets"] = {"n": len(bp), "agree": len(agree), "disagree": len(disagree)}
    save_json(EVO, evo)
    md.append(f'- HF 鏍锋湰鏍″噯锛坣={n_err}锛夛細璁╁垎娈嬪樊 蟽 瀹為檯 {std_err:.2f}锛堟ā鍨嬪綋鍓?{sigma_now}锛?
              + ("鈥斺€斿湪瀹瑰樊鍐咃紝涓嶈皟鏁? if not change_note else ""))
    if evo["stats"].get("buckets"):
        md.append(f'- 瑕嗙洊姒傜巼鍒嗘《锛堥娴嬧啋瀹為檯锛夛細'
                  + "锛?.join(f"{k}:{v}" for k, v in evo["stats"]["buckets"].items()))
    lb = evo.get("live_buckets")
    if lb:
        md.append(f'- 瀹炵洏缃俊搴﹀垎妗讹紙棰勬祴鈫掑疄闄咃紝瑙ｅ喕鏍″噯渚濇嵁锛夛細'
                  + "锛?.join(f"{k}:{v}" for k, v in lb.items())
                  + (f"锛坣鈮LIVE_CAL_N} 鍚庤В鍐诲啀鍒?蟽/P锛? if total >= LIVE_CAL_N
                     else f"锛堟牱鏈笉瓒?{total}/{LIVE_CAL_N}锛屼粎绉疮锛?))
    if ms_md:
        md.extend(ms_md)
    if change_note:
        md.append(f'- {change_note}')
    return change_note, "\n".join(md)


# ---------------------------------------------------------------- 涓绘祦绋?
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="缇庝笢姣旇禌鏃?YYYY-MM-DD锛堥粯璁ょ編涓滀粖澶╋級")
    ap.add_argument("--injury", default="", help='"闃熷悕:鍒嗗€?..." 姝ｅ€?鍓婂急')
    ap.add_argument("--predict", action="store_true", help="璋?nba_predict.py --pick 鍏ヨ处鍚庡嚭绠€鎶?)
    ap.add_argument("--report", action="store_true", help="浠呯敓鎴愮畝鎶ワ紙涓嶉噸澶嶅叆璐︼級")
    ap.add_argument("--evolve", action="store_true", help="浠呰窇杩涘寲鍒嗘瀽")
    ap.add_argument("--backtest", action="store_true", help="鍛ㄦ湡鎬т弗璋ㄥ洖娴? Wilson CI + block bootstrap + 妯″瀷vs甯傚満瀵规瘮")
    ap.add_argument("--snap", action="store_true", help="浠呭綊妗ｄ粖鏃?鏄庢棩 DK 璧旂巼蹇収 (22:00 涓村満鏀剁洏绾? CLV 鏁版嵁婧?")
    ap.add_argument("--bpi", action="store_true", help="浠呮姄鍙?鏌ョ湅 ESPN BPI 瀵圭収鑳滅巼锛? 灏忔椂缂撳瓨锛?)
    a = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8", errors="replace") if hasattr(sys.stdout, "reconfigure") else None

    if a.date:
        date_et = datetime.strptime(a.date, "%Y-%m-%d").date()
    else:
        date_et = datetime.now(ET).date()

    # --- 妯″紡 0锛氫复鍦鸿禂鐜囧揩鐓?(22:00 瀹氭椂浠诲姟; 缇庝笢涓婂崍鈮堟敹鐩樼嚎, 涓?14:00 蹇収鏋勬垚 CLV 涓ゆ椂鐐?
    if a.snap:
        n = 0
        for d in (date_et, date_et + timedelta(days=1)):
            try:
                res = fetch_espn_odds_full(d, archive=True)
                n += len(res)
            except Exception:
                pass
        print(f"[snap] 涓村満璧旂巼蹇収宸插綊妗? +{n} 鏉?鈫?nba_odds_history.json (CLV 鏁版嵁婧?")
        # 鎸傜洏妫€娴?+ 闂ㄧ鑷姩澶嶈窇 (2026-11-10 鏂板): 绔炲僵璁╁垎鎸傜洏鍚庣敤瀹炰环澶嶆牳闂ㄧ瑁佸喅,
        # 缁撴灉鍐?nba_gate_rerun.json; 18:00/22:00/06:30 涓変釜蹇収浠诲姟閮戒細鎵ц (骞傜瓑鏃犲)
        _jc_n = -1
        _jc_date = ""
        try:
            _jc = fetch_jingcai()
            _jc_date = (date_et + timedelta(days=1)).strftime("%Y-%m-%d")
            _today_jc = [g for g in _jc if g.get("date") == _jc_date]
            _jc_n = sum(1 for g in _today_jc if g.get("rangfen") is not None)
            print(f"[snap] 绔炲僵鎸傜洏妫€娴? 鍖椾含 {_jc_date} 鍏?{len(_today_jc)} 鍦? 璁╁垎宸叉寕 {_jc_n} 鍦?)
        except Exception as _e:
            print(f"[snap] 鎸傜洏妫€娴嬪け璐? {_e}")
        if _jc_n > 0:
            try:
                import subprocess as _sp
                _r = _sp.run([sys.executable, os.path.join(BASE, "nba_value_gate.py")],
                             capture_output=True, text=True, timeout=300,
                             encoding="utf-8", errors="replace")
                _txt = _r.stdout or ""
                _k = _txt.find("鏈€缁堣鍐?)
                _verdict = _txt[max(0, _k - 2):].strip()[:1500] if _k >= 0 else _txt[-600:]
                _log = load_json(GATE_RERUN_LOG, [])
                _log.append({"ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                             "jc_date": _jc_date, "spread_games": _jc_n,
                             "verdict": _verdict})
                save_json(GATE_RERUN_LOG, _log[-200:])
                print(f"[snap] 闂ㄧ瀹炰环澶嶈窇瀹屾垚 (璁╁垎鎸傜洏 {_jc_n} 鍦? 鈫?nba_gate_rerun.json")
            except Exception as _e:
                print(f"[snap] 闂ㄧ澶嶈窇澶辫触: {_e}")
        return

    # --- 妯″紡 0b锛欵SPN BPI 瀵圭収鏌ヨ (鍙+缂撳瓨, 鎵嬪姩鏍稿鐢?
    if a.bpi:
        day = fetch_espn_bpi(date_et)
        if not day:
            print(f"[bpi] no ESPN BPI data for {date_et}")
            return
        print(f"ESPN BPI 瀵圭収 路 缇庝笢 {date_et}锛圡atchup Predictor 鍗曞満鑳滅巼锛?)
        for k, v in sorted(day.items(), key=lambda t: -t[1]["away"]):
            a_, h_ = k.split("||")
            print(f'  {a_} @ {h_}: 瀹?{v["away"]:.1f}% / 涓?{v["home"]:.1f}%  ({v["ts"][:16]}Z)')
        return

    # --- 妯″紡 1锛氬璐?杩涘寲锛堥粯璁わ紝鏃?--predict/--report/--evolve/--backtest 鏃讹級
    if not (a.predict or a.report or a.evolve or a.backtest):
        rc, out = run_predict(["--score"])
        print(f"[score] rc={rc}")
        rows = load_csv_rows()
        ledger = load_json(LEDGER, [])
        note, evo_md = evolve(ledger, rows)
        print(note or "[evolve] updated")
        print(evo_md)
        return

    # --- 妯″紡 2锛氫粎杩涘寲
    if a.evolve:
        rows = load_csv_rows()
        note, evo_md = evolve(load_json(LEDGER, []), rows)
        print(note or "[evolve] updated")
        print(evo_md)
        return

    # --- 妯″紡 2b锛氬懆鏈熸€т弗璋ㄥ洖娴?(v2: 鏄惧紡鍖哄垎 ML / 猸愭柟鍚?/ ATS / 甯傚満鍩哄噯)
    if a.backtest:
        from nba_eval import evaluate_ledger, render_md, load_hf_map
        led = load_json(LEDGER, [])
        if not any(r.get("scored") for r in led):
            print("[backtest] no scored games in ledger")
            return
        res = evaluate_ledger(led, load_hf_map())
        report = render_md(res, title="NBA 鍥炴祴鎶ュ憡 v2 (ML / 猸愭柟鍚?/ ATS / 甯傚満鍩哄噯)")
        print(report)
        bt_path = os.path.join(BASE, "nba_backtest_report.md")
        with open(bt_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(report + "\n")
        print(f"\n[backtest] report saved 鈫?{bt_path}")
        return

    # --- 绠€鎶ユā寮忥紙--predict / --report锛?
    # 闃块噷浜戞暟鎹簮鎺㈡祴锛堥獙璇佺鐐瑰彲杈炬€?+ 杩斿洖鏍煎紡锛岀粨鏋滆繘 daily_run.log锛?
    try:
        from nba_aliyun_data import fetch_aliyun_odds
        _ao = fetch_aliyun_odds(date_et.strftime("%Y-%m-%d"))
        print(f"[aliyun-probe] 椤跺眰绫诲瀷={type(_ao).__name__}")
        if isinstance(_ao, dict):
            print(f"[aliyun-probe] keys: {list(_ao.keys())}")
            _m = _ao.get("matches")
            print(f"[aliyun-probe] matches绫诲瀷={type(_m).__name__}")
            if isinstance(_m, list) and _m:
                _g0 = _m[0]
                print(f"[aliyun-probe] matches[0]绫诲瀷={type(_g0).__name__}")
                if isinstance(_g0, dict):
                    print(f"[aliyun-probe] matches[0] keys={list(_g0.keys())}")
                    print(f"[aliyun-probe] matches[0]鍐呭={json.dumps(_g0, ensure_ascii=False)[:2000]}")
                else:
                    print(f"[aliyun-probe] matches[0]鍐呭={repr(_g0)[:2000]}")
            elif isinstance(_m, dict):
                print(f"[aliyun-probe] matches keys={list(_m.keys())[:10]}")
                _mv0 = list(_m.values())[0] if _m else None
                print(f"[aliyun-probe] matches[绗竴涓€糫绫诲瀷={type(_mv0).__name__}")
                if isinstance(_mv0, dict):
                    print(f"[aliyun-probe] matches[绗竴涓€糫 keys={list(_mv0.keys())}")
                    print(f"[aliyun-probe] matches[绗竴涓€糫鍐呭={json.dumps(_mv0, ensure_ascii=False)[:2000]}")
        elif isinstance(_ao, list) and _ao:
            _g0 = _ao[0]
            print(f"[aliyun-probe] 鏍锋湰绫诲瀷={type(_g0).__name__}")
            if isinstance(_g0, dict):
                print(f"[aliyun-probe] keys={list(_g0.keys())}")
                print(f"[aliyun-probe] 鍐呭={json.dumps(_g0, ensure_ascii=False)[:2000]}")
    except Exception as _e:
        print(f"[aliyun-probe] 澶辫触: {_e}")
    ledger = load_json(LEDGER, [])
    day = match_ledger(ledger, date_et)
    if a.predict:
        if day:
            print("[pick] already logged for this date, skip pick")
        else:
            # 鍦烘鏉ユ簮锛欵SPN 璁板垎鏉匡紙鍏嶈垂鏃?key锛?
            sched = fetch_espn_odds(date_et)
            if not sched:
                print("[pick] no ESPN schedule for date; abort")
                return
            try:
                fetch_espn_odds_full(date_et, archive=True)  # 涓嬫敞鏃剁偣蹇収 (CLV before 鐐? 2026-10-29 琛?
            except Exception:
                pass
            args = ["--pick"] + [f'{g["away_en"]} @ {g["home_en"]}' for g in sched]
            args += ["--date", date_et.strftime("%Y-%m-%d"), "--log"]
            if a.injury:
                args += ["--injury", a.injury]
            rc, out = run_predict(args)
            print(f"[pick] rc={rc} games={len(sched)}")
            if rc != 0:
                print(out[-1500:])
                return
    day = match_ledger(load_json(LEDGER, []), date_et)
    if not day:
        print(f"[report] no ledger rows for {date_et}, nothing to report")
        return

    games = fetch_jingcai()
    src_note = "jingcai"
    # 绔炲僵椤电敤鍖椾含姣旇禌鏃ワ紙缇庝笢+1锛夛紝鍙拌处鐢ㄧ編涓滄棩鏈?
    jc_date = (date_et + timedelta(days=1)).strftime("%Y-%m-%d")
    games = [g for g in games if g["date"] == jc_date] or \
            [g for g in fetch_espn_odds(date_et)]
    if games and games[0]["src"] == "espn":
        src_note = "espn"

    rows = load_csv_rows()
    rows26 = [r for r in rows if r.get("season") == "2026-27"]
    rec26 = season_records(rows26)
    # HF 鏁版嵁鍛ㄦ洿婊炲悗: 鐢?ESPN 杩?4 鏃ュ凡瀹岃禌 + 鍙拌处宸茬粨绠楀満琛ラ綈鍏跺悗鎴樼哗 (鍘婚噸)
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
    # 浼ょ梾: 鍙屾牸寮忚В鏋?鐞冨憳绾т紭鍏? 闃熶紞绾у厬搴? 2026-10-28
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
        bpi = fetch_espn_bpi(date_et)      # 鎻愬墠鎶撳彇: writeback 闇€瑕佽禌鍓?BPI 鍏ュ彴璐?(2026-11-10)
    except Exception as e:
        print(f"[bpi] failed: {e}")
        bpi = {}
    writeback_stars(date_et, analyzed, bpi=bpi)      # 鏄熺骇/淇″彿/BPI 鍏ヨ处 鈫?瀵硅处鍚庡彲鍋氭槦绾т笌 BPI 鏍″噯
    note, evo_md = evolve(load_json(LEDGER, []), rows)
    # 鎶曡祫鏀剁泭鏁版嵁鍏堥噸寤?(2026-11-10 鈶よ妭): build_track 绾枃浠舵搷浣滃箓绛? 浠婃櫒缁撶畻鍗虫椂鍙嶆槧杩涚畝鎶?
    # 鍐欑洏鍚庣殑 JT.run 鍐嶄互鏂扮畝鎶ュ埛鏂扮嫭绔嬭拷韪〃
    try:
        import nba_jc_track as JT
        JT.build_track(quiet=True)
    except Exception as _e:
        print(f"[jc-track] 宓屽叆鍓嶉噸寤鸿烦杩? {_e}")
    md = build_report(date_et, analyzed, evo_md, injuries, bpi=bpi)
    fn = os.path.join(BASE, f'nba_report_{date_et.strftime("%Y%m%d")}.md')
    with open(fn, "w", encoding="utf-8") as f:
        f.write(md)
    # 淇濆瓨 analyzed 鏁版嵁渚?HTML 鎶ュ憡鐢熸垚锛堝惈杩戝喌/浜ゆ墜/浼ゅ仠/鐩樺彛/瀹氫环/铻嶅悎姒傜巼锛?
    try:
        analyzed_fn = os.path.join(BASE, f'nba_analyzed_{date_et.strftime("%Y%m%d")}.json')
        with open(analyzed_fn, "w", encoding="utf-8") as f:
            json.dump(analyzed, f, ensure_ascii=False)
    except Exception:
        pass
    # 娣辫壊缃戦〉鐗堢畝鎶?(2026-11-10 鐢ㄦ埛閫夊畾: md 涓哄敮涓€浜嬪疄婧? html 浠呮覆鏌? 姣忔棩鑷姩, 澶辫触涓嶅奖鍝嶄富娴佺▼)
    try:
        fn_html = fn[:-3] + ".html"
        with open(fn_html, "w", encoding="utf-8") as f:
            f.write(md_to_html(md))
        print(f"[report] 缃戦〉鐗堢畝鎶ュ凡鐢熸垚 鈫?{fn_html}")
    except Exception as _e:
        print(f"[report] 缃戦〉鐗堢敓鎴愯烦杩? {_e}")
    # 绾告湰绾簨瑙嗚鍗＄墖 (2026-12-04 鐢ㄦ埛瑕佹眰: 绠€鎶ヤ篃杩欐牱鍛堢幇 + 鏈€浼橀€夋嫨琛?
    try:
        fn_card = fn[:-3] + "_card.html"
        card_html = generate_visual_card(date_et, analyzed)
        with open(fn_card, "w", encoding="utf-8") as f:
            f.write(card_html)
        print(f"[report] 瑙嗚鍗＄墖宸茬敓鎴?鈫?{fn_card}")
    except Exception as _e:
        print(f"[report] 瑙嗚鍗＄墖鐢熸垚璺宠繃: {_e}")
    print(f"[report] {len(analyzed)} games, src={src_note}, saved={fn}")
    # 2026-11-07 绔炲僵璧旂巼蹇収 + 猸愰噸鐐逛覆100鍏冭拷韪〃 (骞傜瓑, 澶辫触涓嶅奖鍝嶄富娴佺▼)
    try:
        import nba_jc_track as JT
        JT.run(do_snap=True, do_track=True, quiet=True)
        print("[jc-track] 绔炲僵蹇収+杩借釜琛ㄥ凡鏇存柊")
    except Exception as _e:
        print(f"[jc-track] 璺宠繃: {_e}")


def writeback_stars(date_et, analyzed, bpi=None):
    """鎶婃槦绾?淇″彿/BPI 瀵圭収鍐欏洖鍙拌处瀵瑰簲璁板綍 (瀵硅处鍚庝緵 evolve 鍋氭槦绾т笌 BPI 鍒嗘《鏍″噯)
    2026-11-10 鏂板: bpi_home (ESPN Matchup Predictor 涓婚槦鑳滅巼%) 鍏ュ彴璐?鈫?
    BPI 瀵圭収鍒嗘《鑷粖鏃ヨ捣绉疮 (鍘嗗彶鍦烘棤璧涘墠 BPI, 鏃犳硶琛ュ綍)"""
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
                    e["bpi_home"] = b.get("home")     # 涓婚槦鑳滅巼 % (璧涘墠蹇収)
                    changed = True
    if changed:
        save_json(LEDGER, led)


# ---------------------------------------------------------------- 鍏ㄨ嚜鍔ㄩ娴嬮摼
def autopredict(date_et=None):
    """2026-11-07 鎵撳寘: 涓€閿棤浜哄€煎畧棰勬祴閾撅紙鏇夸唬 14:00 浠诲姟鐨?8 姝ヤ汉鑲夊懡浠わ級
    瀵硅处+杩涘寲 鈫?EPM 鍒锋柊(澶辫触娌跨敤缂撳瓨) 鈫?ESPN 浼ょ梾鑷姩鎷间覆 鈫?--predict 鈫?injury_days
    璁捐瑕佺偣:
      路 浼ょ梾涓插彧瑕嗙洊褰撴棩鍙傝禌闃? Out/Doubtful/Questionable 涓夋。鍏ヤ覆 (Day-To-Day=鎺ヨ繎澶嶅嚭, 鎺掗櫎)
      路 roster 鏉冨▉鏄犲皠绾犳 ESPN 浼ょ梾鎺ュ彛鎸傞敊闃熼棶棰?(澶嶇敤 nba_injury_alert.fetch_espn_injuries)
      路 姣忔澶辫触闄嶇骇缁х画骞跺湪绠€鎶ユ敞鏄? 涓嶄腑鏂富閾?(瀵归綈"鏌愭缃戠粶澶辫触璺宠繃璇ユ"鎯緥)
    """
    date_et = date_et or datetime.now(ET).date()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    notes = []

    # --- 1) 瀵硅处 + 杩涘寲 ---
    rc, out = run_predict(["--score"])
    print(f"[auto/score] rc={rc}")
    if rc != 0:
        notes.append("瀵硅处瀛愯繘绋嬪紓甯?rc=%d), 宸茶烦杩? % rc)

    # --- 2) HF 鏇存柊 (浠呭懆涓€; 瀛愯繘绋嬭窇瀹岃嚜鍔ㄨ繘浜や簰妯″紡, stdin 鍠?q 骞插噣閫€鍑? ---
    try:
        if date_et.weekday() == 0:
            p = subprocess.run([sys.executable, os.path.join(BASE, "nba_predict.py"), "--update"],
                               input="\n\nq\n", capture_output=True, text=True,
                               encoding="utf-8", errors="replace", cwd=BASE, timeout=300)
            print(f"[auto/update] rc={p.returncode} (鍛ㄤ竴 HF 鏁版嵁闆嗗埛鏂?")
    except Exception as e:
        notes.append(f"HF 鏇存柊璺宠繃: {e}")

    # --- 3) EPM 鍒锋柊 (澶辫触娌跨敤鏃х紦瀛? 寮曟搸鏈夊厹搴曢摼) ---
    try:
        p = subprocess.run([sys.executable, os.path.join(BASE, "nba_epm_fetch.py")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=BASE, timeout=120)
        ok = p.returncode == 0
        print(f"[auto/epm] rc={p.returncode}" + ("" if ok else " (澶辫触, 娌跨敤鏃х紦瀛?"))
        if not ok:
            notes.append("EPM 婧愭姄鍙栧け璐? 宸叉部鐢ㄦ棫缂撳瓨鎶樼畻褰卞搷鍒?)
    except Exception as e:
        notes.append(f"EPM 鍒锋柊璺宠繃: {e}")
        print(f"[auto/epm] 璺宠繃: {e}")

    # --- 4) ESPN 浼ょ梾 鈫?鎸夊弬璧涢槦鑷姩鎷肩悆鍛樼骇浼ょ梾涓?---
    inj_str = ""
    teams_of_day = set()
    try:
        sched = fetch_espn_odds(date_et)
        if sched:
            for g in sched:
                teams_of_day.add(g["away_en"]); teams_of_day.add(g["home_en"])
        else:
            notes.append("ESPN 璧涚▼鎷夊彇澶辫触, 浼ょ梾鎸夊叏閮ㄤ激鍛樺厹搴曡繃婊?)
    except Exception as e:
        notes.append(f"ESPN 璧涚▼寮傚父: {e}")
    if not sched:
        print("[auto/sched] no ESPN schedule for date; 浼ょ梾鎷间覆鎸夊叏閲忚繃婊?)
    try:
        from nba_injury_alert import fetch_espn_injuries
        cur = fetch_espn_injuries()          # {team_en: {player: {status, date}}}
        keep = ("Out", "Doubtful", "Questionable")
        parts = []
        for team_en, players in sorted(cur.items()):
            if teams_of_day and team_en not in teams_of_day:
                continue                      # 鍙甫褰撴棩鍙傝禌闃? 闃叉紡闃熶篃闃插櫔澹?
            names = ["%s:%s" % (nm, v["status"]) for nm, v in players.items()
                     if v.get("status") in keep]
            if names:
                parts.append("%s=%s" % (EN2CN.get(team_en, team_en), ";".join(names)))
        inj_str = ",".join(parts)
        n_players = sum(p.count(";") + 1 for p in parts)
        print(f"[auto/injury] 鍙傝禌闃?{len(teams_of_day)} 鏀?| 浼ゅ憳 {n_players} 浜哄叆涓?
              + (f" | 鏈瘑鍒槦 {len(cur) - len(parts)} 鍧?闈炲弬璧涢槦)" if cur else ""))
        if not inj_str:
            notes.append("浼ょ梾绔偣绌?鍏ㄤ负 Day-To-Day, 鏈棰勬祴鏃犱激鐥呭弬鏁?)
    except Exception as e:
        notes.append(f"ESPN 浼ょ梾绔偣澶辫触, 鏈棰勬祴鏃犱激鐥呭弬鏁? {e}")
        print(f"[auto/injury] 澶辫触: {e}")

    # --- 5) 棰勬祴 + 绠€鎶?(澶嶇敤 --predict 鍏ㄦ祦绋? 鍏ヨ处/绔炲僵/H2H/杩涘寲/鎶ュ憡) ---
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
        print("[auto] 鈿?predict 瀛愯繘绋嬪け璐? 瑙佷笂鏂硅緭鍑?)
        return 1

    # --- 6) 浼ょ梾缂哄腑鏃堕暱閲囬泦 (骞傜瓑, 鍐荤粨鏍″噯鏁版嵁搴曞骇, 涓嶅彲璺宠繃) ---
    try:
        p2 = subprocess.run([sys.executable, os.path.join(BASE, "nba_injury_days.py")],
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            cwd=BASE, timeout=180)
        line = (p2.stdout or "").strip().splitlines()
        print("[auto/inj-days] " + (line[0] if line else "rc=%d" % p2.returncode))
        if p2.returncode != 0:
            notes.append("浼ょ梾鏃堕暱閲囬泦瀛愯繘绋嬪紓甯?)
    except Exception as e:
        notes.append(f"浼ょ梾鏃堕暱閲囬泦璺宠繃: {e}")

    # --- 7) 绠€鎶ュ熬閮ㄨˉ娉ㄨ嚜鍔ㄩ摼杩愯鐘跺喌 ---
    if notes:
        fn = os.path.join(BASE, f'nba_report_{date_et.strftime("%Y%m%d")}.md')
        try:
            with open(fn, "a", encoding="utf-8") as f:
                f.write("\n## 鈿欙笍 鑷姩閾捐繍琛屾敞璁癨n\n" + "\n".join("- " + t for t in notes) + "\n")
        except Exception:
            pass
    print("[auto] 鉁?鍏ㄨ嚜鍔ㄩ娴嬮摼瀹屾垚: 瀵硅处鈫扙PM鈫掍激鐥呮嫾涓测啋棰勬祴鍏ヨ处鈫掔畝鎶モ啋鏃堕暱閲囬泦"
          + (f" | 娉ㄨ {len(notes)} 鏉? if notes else ""))
    return 0


if __name__ == "__main__":
    if "--autopredict" in sys.argv:
        i = sys.argv.index("--autopredict")
        d = None
        if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
            d = datetime.strptime(sys.argv[i + 1], "%Y-%m-%d").date()
        sys.exit(autopredict(d))
    main()
