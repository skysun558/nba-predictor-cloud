# -*- coding: utf-8 -*-
"""nba_jc_track.py — 竞彩(500网)赔率快照 + ⭐重点让分组合串 100 元收益追踪
=====================================================================
背景 (2026-11-07 用户需求): 简报③节让分串赔率此前按 1.75 保守假设, 非竞彩实价。
本工具补齐两件事:
  1. 每日抓取 500 网 trade.500.com/jclq 的竞彩挂牌赔率 (独赢 + 让分胜负 + 大小分,
     让分/大小分开售后自动捕获), 归档 nba_jc_odds.json (开盘≈首次快照);
  2. 每日取简报⭐重点让分组合串 (终版优先: _2100 > 无后缀 > _v1400) 模拟 100 元
     下注, 用台账 actual_margin 结算, 幂等重建 竞彩100元追踪.md 表格。

赔率口径:
  - 竞彩实价: 快照捕获后自动采用 (竞彩挂牌后基本不动);
  - 未捕获 (历史回填期/未开售): 按 1.75 估算并标 * (与简报保守假设一致)。
结算口径: 台账 actual_margin (主队-客队) + 让分线; (队为主 ? am : -am) + line > 0 = 覆盖。

用法:
  python nba_jc_track.py            # 快照 + 重建追踪表 (默认)
  python nba_jc_track.py --snap     # 仅快照
  python nba_jc_track.py --track    # 仅重建追踪表
  python nba_jc_track.py --report   # 打印汇总
双击入口: 竞彩100追踪.bat
"""
import datetime
import glob
import io
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
JC_ODDS_FILE = os.path.join(BASE, "nba_jc_odds.json")
TRACK_MD = os.path.join(BASE, "竞彩100元追踪.md")
LEDGER_FILE = os.path.join(BASE, "nba_predictions_log.json")

STAKE = 100.0          # 每日重点串模拟注金 (用户指定)
ASSUME = 1.75          # 让分赔率未捕获时的保守估算 (与简报口径一致)
SNAP_CAP = 3000        # 快照条数上限

# CN→EN 映射: 惰性取自 nba_daily_report (单一事实源), 失败退回本地副本
_CN2EN_LOCAL = {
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


def _cn2en():
    try:
        from nba_daily_report import CN2EN
        return CN2EN
    except Exception:
        return dict(_CN2EN_LOCAL)


# ---------------------------------------------------------------- ① 抓取
def fetch_jc_board():
    """抓 500 网竞彩篮球页 (GBK) 全部场次全玩法赔率; 失败返回 []"""
    import urllib.request
    url = "https://trade.500.com/jclq/"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read().decode("gbk", errors="ignore")
    except Exception:
        return []
    games = []
    for tr in re.findall(r'<tr class="bet-tb-tr[^>]*>.*?</tr>', html, re.S):
        def attr(name):
            m = re.search(r'data-%s="([^"]*)"' % name, tr)
            return m.group(1) if m else None
        num, lg = attr("matchnum"), attr("simpleleague") or ""
        if not num:
            continue
        try:
            rangfen = float(attr("rangfen")) if attr("rangfen") else None
            yszf = float(attr("yszf")) if attr("yszf") else None
        except ValueError:
            rangfen = yszf = None

        def _odds2(snippet):
            """两玩法按钮区 → (第一赔率, 第二赔率); 未开售/解析失败 → None"""
            if not snippet or "未开售" in snippet:
                return None, None
            vals = re.findall(r'data-sp="([\d.]+)"', snippet)
            if len(vals) < 2:
                vals = re.findall(r'<i>([\d.]+)</i>', snippet)
            if len(vals) < 2:
                return None, None
            try:
                return float(vals[0]), float(vals[1])
            except ValueError:
                return None, None

        # 独赢 (td-pei, 顺序=客/主)
        oa = oh = None
        m_pei = re.search(r'<td class="td td-pei"[^>]*>(.*?)</td>', tr, re.S)
        if m_pei:
            sp = re.findall(r'<span>([\d.]+)</span>', m_pei.group(1))
            if len(sp) >= 2:
                try:
                    oa, oh = float(sp[0]), float(sp[1])
                except ValueError:
                    pass
        # 让分胜负 (betbtn-row-rfsf, 开售后按钮含赔率, 顺序=客/主)
        m_rf = re.search(r'betbtn-row-rfsf">(.*?)</td>', tr, re.S)
        rf_a, rf_h = _odds2(m_rf.group(1) if m_rf else None)
        # 大小分 (betbtn-row-dxf, 顺序=大/小)
        m_dx = re.search(r'betbtn-row-dxf">(.*?)</td>', tr, re.S)
        dx_o, dx_u = _odds2(m_dx.group(1) if m_dx else None)

        games.append({
            "num": num, "league": lg, "date": attr("matchdate"), "time": attr("matchtime"),
            "home_cn": attr("homesxname"), "away_cn": attr("awaysxname"),
            "rangfen": rangfen, "yszf": yszf,
            "odds_away": oa, "odds_home": oh,                 # 独赢
            "rfsf_away": rf_a, "rfsf_home": rf_h,             # 让分胜负 (None=未开售)
            "dxf_over": dx_o, "dxf_under": dx_u,               # 大小分 (None=未开售)
        })
    return games


_BOARD_CACHE = None


def board_cached():
    """单进程内缓存抓取结果 (报告生成多处查询时只抓一次)"""
    global _BOARD_CACHE
    if _BOARD_CACHE is None:
        _BOARD_CACHE = fetch_jc_board()
    return _BOARD_CACHE


def rfsf_for(num):
    """竞彩编号 → (让分客赔, 让分主赔); 未开售/未收录 →"""
    for g in board_cached():
        if g["num"] == num:
            return g["rfsf_away"], g["rfsf_home"]
    return None, None


# ---------------------------------------------------------------- ② 快照归档
def snap(quiet=False):
    games = [g for g in board_cached() if "美职" in (g.get("league") or "")]
    if not games:
        if not quiet:
            print("[jc-snap] 未抓到美职篮场次 (网络失败或无在售)")
        return False
    hist = []
    if os.path.exists(JC_ODDS_FILE):
        try:
            with io.open(JC_ODDS_FILE, "r", encoding="utf-8") as f:
                hist = json.load(f)
        except Exception:
            hist = []
    hist.append({"ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                 "games": games})
    hist = hist[-SNAP_CAP:]
    with io.open(JC_ODDS_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=1)
    n_rf = sum(1 for g in games if g["rfsf_away"] and g["rfsf_home"])
    if not quiet:
        print("[jc-snap] 快照 %d 场美职篮 (让分实价 %d 场已开售) -> %s"
              % (len(games), n_rf, os.path.basename(JC_ODDS_FILE)))
    return True


def _load_snaps():
    if not os.path.exists(JC_ODDS_FILE):
        return []
    try:
        with io.open(JC_ODDS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _latest_rfsf_map():
    """竞彩编号 → (让分客赔, 让分主赔) — 取最新含该编号的快照"""
    out = {}
    for s in _load_snaps():
        for g in s.get("games", []):
            if g.get("rfsf_away") and g.get("rfsf_home"):
                out[g["num"]] = (g["rfsf_away"], g["rfsf_home"])
    return out


# ---------------------------------------------------------------- ③ 简报解析
def find_final_reports():
    """{美东日期(YYYY-MM-DD): (路径, 版本标签)} — 终版优先 _2100 > 无后缀 > _v1400"""
    rank = {"_2100": 0, "": 1, "_v1400": 2}
    out = {}
    for p in glob.glob(os.path.join(BASE, "nba_report_*.md")):
        b = os.path.basename(p)
        m = re.match(r'nba_report_(\d{8})(_2100|_v1400)?\.md$', b)
        if not m:
            continue
        d = "%s-%s-%s" % (m.group(1)[:4], m.group(1)[4:6], m.group(1)[6:8])
        suf = m.group(2) or ""
        if d not in out or rank[suf] < rank[out[d][2]]:
            label = {"_2100": "终版21:00", "": "初版", "_v1400": "14:00备份"}[suf]
            out[d] = (p, label, suf)
    return dict(sorted(out.items()))


def parse_report(path):
    """简报 → (场次表 {num: (away_cn, home_cn)}, star_legs [(队名, 让分线)] 或 None)"""
    with io.open(path, "r", encoding="utf-8") as f:
        md = f.read()
    games = {}
    for num, away, home in re.findall(
            r'^\|\s*(周[一二三四五六日]\d+)\s*\|\s*([^|]+?)\s*@\s*([^|]+?)\s*\|', md, re.M):
        games[num] = (away.strip(), home.strip())
    star = None
    m = re.search(r'重点让分组合串[^：]*：(.+?)(?:≈|（)', md)
    if m:
        legs = re.findall(r'([\u4e00-\u9fa5A-Za-z0-9]+)\s*([+-]\d+\.\d+)', m.group(1))
        if len(legs) >= 2:
            star = [(t, float(v)) for t, v in legs[:2]]
    return games, star


# ---------------------------------------------------------------- ④ 结算
def _ledger_by_date():
    if not os.path.exists(LEDGER_FILE):
        return {}
    try:
        with io.open(LEDGER_FILE, "r", encoding="utf-8") as f:
            led = json.load(f)
    except Exception:
        return {}
    out = {}
    for r in led:
        if r.get("game_date"):
            out.setdefault(r["game_date"], []).append(r)
    return out


def settle_leg(game_date, team_en, line, led_by_date):
    """→ (状态, am) 状态: cover/nocover/pending/nomatch"""
    for r in led_by_date.get(game_date, []):
        is_home = (r.get("home") == team_en)
        if is_home or (r.get("away") == team_en):
            am = r.get("actual_margin")
            if r.get("scored") and am is not None:
                return ("cover" if (am if is_home else -am) + line > 0 else "nocover"), am
            return "pending", am
    return "nomatch", None


# ---------------------------------------------------------------- ⑤ 追踪表
def build_track(quiet=False):
    reports = find_final_reports()
    if not reports:
        if not quiet:
            print("[jc-track] 无简报文件, 跳过")
        return None
    cn2en = _cn2en()
    led_by_date = _ledger_by_date()
    rfsf_map = _latest_rfsf_map()

    rows, leg_rows = [], []
    for d in sorted(reports):
        path, label, suf = reports[d]
        games, star = parse_report(path)
        if star is None:
            rows.append({"date": d, "label": label, "legs": None, "note": "空仓/无重点串",
                         "odds": [], "parlay": None, "pl": 0.0, "status": "空仓"})
            continue
        leg_infos = []
        for team_cn, line in star:
            team_en = cn2en.get(team_cn)
            num, side, status, am, odds, est = None, None, "nomatch", None, ASSUME, True
            # 场次映射: 简报①表找该队 → 竞彩编号 + 主/客
            for n, (away_cn, home_cn) in games.items():
                if team_cn == home_cn:
                    num, side = n, "home"
                    break
                if team_cn == away_cn:
                    num, side = n, "away"
                    break
            if team_en:
                status, am = settle_leg(d, team_en, line, led_by_date)
            if num and num in rfsf_map:
                odds = rfsf_map[num][1 if side == "home" else 0]
                est = False
            leg_infos.append({"team_cn": team_cn, "line": line, "num": num, "side": side,
                              "status": status, "am": am, "odds": odds, "est": est})
        # 组合结算: 任一腿未覆盖 → 输; 全覆盖 → 赢; 其余 → 待/未匹配
        sts = [l["status"] for l in leg_infos]
        if "nocover" in sts:
            outcome, pl = "✗", -STAKE
        elif "nomatch" in sts:
            outcome, pl = "？未匹配", 0.0
        elif "pending" in sts:
            outcome, pl = "待结算", 0.0
        else:
            po = 1.0
            for l in leg_infos:
                po *= l["odds"]
            outcome, pl = "✅", round(STAKE * (po - 1), 1)
        parlay_odds = None
        if len(leg_infos) == 2 and all(l["odds"] for l in leg_infos):
            parlay_odds = round(leg_infos[0]["odds"] * leg_infos[1]["odds"], 2)
        rows.append({"date": d, "label": label, "legs": leg_infos, "note": "",
                     "odds": [l["odds"] for l in leg_infos], "parlay": parlay_odds,
                     "status": outcome, "pl": pl})
        for l in leg_infos:
            leg_rows.append({"date": d, **l})

    # ---- 汇总 ----
    settled = [r for r in rows if r["status"] in ("✅", "✗")]
    n_win = sum(1 for r in settled if r["status"] == "✅")
    stake_sum = round(STAKE * len(settled), 1)
    pl_sum = round(sum(r["pl"] for r in settled), 1)
    roi = (pl_sum / stake_sum * 100) if stake_sum else 0.0

    L = []
    L.append("# 竞彩⭐重点串 100 元收益追踪\n")
    L.append("> 生成: %s ｜ 规则: 每日取简报⭐重点让分组合串（终版优先 21:00 > 初版 > 14:00 备份），"
             "模拟 100 元下注\n> 赔率: 竞彩让分胜负实价（快照捕获后自动采用，挂牌后基本不动）；"
             "未捕获按 1.75 估算并标 \\*\n> 结算: 台账 actual_margin（主队-客队）；"
             "让分覆盖 = 队伍分差 + 让分线 > 0；组合任一腿失败即整串失败\n"
             % datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))

    L.append("## 每日注单（100 元/日）\n")
    L.append("| 美东日期 | 版本 | 重点串 | 腿1 | 腿2 | 组合赔率 | 结果 | 当日盈亏 |")
    L.append("|---|---|---|---|---|---|---|---|")
    cum, cum_n = 0.0, 0
    for r in rows:
        if r["legs"] is None:
            L.append("| %s | %s | —空仓/无推荐 | — | — | — | %s | 0.0 |"
                     % (r["date"][5:], r["label"], r["status"]))
            continue
        legs_txt = " + ".join("%s %+.1f" % (l["team_cn"], l["line"]) for l in r["legs"])
        o_txt = ["%.2f%s" % (o, "*" if l["est"] else "")
                 for o, l in zip(r["odds"], r["legs"])]
        while len(o_txt) < 2:
            o_txt.append("—")
        po = "%.2f" % r["parlay"] if r["parlay"] else "—"
        if r["status"] in ("✅", "✗"):
            cum += r["pl"]; cum_n += 1
            pl_txt = "%+.1f" % r["pl"]
        else:
            pl_txt = r["status"]
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s |"
                 % (r["date"][5:], r["label"], legs_txt, o_txt[0], o_txt[1], po,
                    r["status"], pl_txt))
    L.append("")
    L.append("**累计（仅已结算注单）**：投入 %s 元 × %d 注 ｜ 盈亏 **%+.1f 元** ｜ 命中 %d/%d ｜ ROI **%+.1f%%**\n"
             % ("%.0f" % STAKE, len(settled), pl_sum, n_win, len(settled), roi))

    L.append("## 腿明细\n")
    L.append("| 美东日期 | 腿 | 竞彩编号 | 主/客 | 让分线 | 实际分差(主视角) | 覆盖 | 赔率 |")
    L.append("|---|---|---|---|---|---|---|---|")
    st_cn = {"cover": "✓", "nocover": "✗", "pending": "待", "nomatch": "？"}
    for l in leg_rows:
        am_txt = ("%+d" % l["am"]) if l["am"] is not None else "未结"
        L.append("| %s | %s %+.1f | %s | %s | %+.1f | %s | %s | %.2f%s |"
                 % (l["date"][5:], l["team_cn"], l["line"], l["num"] or "—",
                    "主" if l["side"] == "home" else "客", l["line"],
                    am_txt, st_cn[l["status"]], l["odds"], "*" if l["est"] else ""))

    L.append("\n## 说明")
    L.append("- \\* = 竞彩让分赔率未捕获（历史回填期未建快照或玩法未开售），按 1.75 估算；")
    L.append("  今日起新注单将在快照捕获实价后自动替换（`nba_jc_odds.json` 归档）。")
    L.append("- 待结算/未匹配行不计入累计；开拓者@湖人等个别场以台账结算后自动补齐。")
    L.append("- 11-03 无简报（当日未生成），不计入。追踪起点 2026-10-28（⭐重点串格式定稿日）。")
    L.append("- 本表为模拟收益记录，用于检验⭐重点串的真实盈利能力；不构成投注建议。")
    L.append("")
    md = "\n".join(L)
    with io.open(TRACK_MD, "w", encoding="utf-8") as f:
        f.write(md)
    if not quiet:
        print("[jc-track] 追踪表已更新 -> %s" % os.path.basename(TRACK_MD))
        print("           累计: %d 注已结算, 命中 %d, 盈亏 %+.1f 元 (ROI %+.1f%%)"
              % (len(settled), n_win, pl_sum, roi))
    return {"n": len(settled), "win": n_win, "pl": pl_sum, "roi": roi}


# ---------------------------------------------------------------- ⑥ 入口
def run(do_snap=True, do_track=True, quiet=False):
    if do_snap:
        snap(quiet=quiet)
    if do_track:
        return build_track(quiet=quiet)
    return None


def main():
    args = sys.argv[1:]
    if "--snap" in args:
        snap()
    elif "--report" in args:
        build_track()
        snaps = _load_snaps()
        print("快照档案: %d 条" % len(snaps))
        if snaps:
            print("最新: %s (%d 场)" % (snaps[-1]["ts"], len(snaps[-1]["games"])))
    elif "--track" in args:
        build_track()
    else:
        run()


if __name__ == "__main__":
    main()
