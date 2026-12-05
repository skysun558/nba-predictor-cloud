# -*- coding: utf-8 -*-
"""NBA 工具链 · 集成桩测试 (enrich 信号/星级/伤停展示层)
   enrich() 全参数化输入, 无网络; 用今日真实口径数字构造夹具
   (太阳@勇士 fade ⭐⭐⭐ 场 = 2026-11-02 简报实测锚点)"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import nba_daily_report as DR
import nba_gate_core as GC

PASS, FAIL = [], []


def chk(name, cond):
    (PASS if cond else FAIL).append(name)


# ---- 夹具 1: 太阳@勇士 fade ⭐⭐⭐ (今日简报实测数字) ----
g1 = {"num": "周一316", "date": "2026-11-03", "src": "jingcai",
      "home_cn": "勇士", "away_cn": "太阳",
      "rangfen": -4.5, "yszf": 228.5, "odds_away": 2.47, "odds_home": 1.53}
led1 = {"game_date": "2026-11-02", "home": "Golden State Warriors", "away": "Phoenix Suns",
        "margin": -1.4, "p_home": 46.0, "total": 226, "mkt_total": 228.5,
        "inj_audit": {
            "away": [{"player": "Mark Williams", "status": "Out", "pts": 0.6, "src": "EPM"}],
            "home": [{"player": "Stephen Curry", "status": "Out", "pts": 5.6, "src": "EPM"},
                     {"player": "Jimmy Butler III", "status": "Out", "pts": 3.6, "src": "EPM"}]},
        "pick": False, "pick_dir": ""}

# ---- 夹具 2: neutral 场 (小分歧) ----
g2 = {"num": "周一998", "date": "2026-11-03", "src": "jingcai",
      "home_cn": "湖人", "away_cn": "热火",
      "rangfen": -1.5, "yszf": 238.5, "odds_away": 2.06, "odds_home": 1.74}
led2 = {"game_date": "2026-11-02", "home": "Los Angeles Lakers", "away": "Miami Heat",
        "margin": 2.0, "p_home": 52.0, "total": 236, "mkt_total": 238.5, "pick": False}

# ---- 夹具 3: fade_home 看高 ⭐⭐ 场 (8pp+ 分歧) ----
g3 = {"num": "周一997", "date": "2026-11-03", "src": "jingcai",
      "home_cn": "快船", "away_cn": "猛龙",
      "rangfen": 5.5, "yszf": 221.5, "odds_away": 1.48, "odds_home": 2.55}
led3 = {"game_date": "2026-11-02", "home": "Los Angeles Clippers", "away": "Toronto Raptors",
        "margin": 2.9, "p_home": 58.0, "total": 219, "mkt_total": 221.5, "pick": False}

games = [g1, g2, g3]
ledger_day = [led1, led2, led3]
rec26 = {"Phoenix Suns": [1, 3, -50], "Golden State Warriors": [4, 3, 20],
         "Miami Heat": [2, 4, -19], "Los Angeles Lakers": [5, 2, 37],
         "Toronto Raptors": [3, 3, 47], "Los Angeles Clippers": [1, 5, -44]}
inj_audit_param = {"Miami Heat": [{"player": "Tim Hardaway Jr.", "status": "Day-To-Day",
                                   "pts": 0.2, "src": "EPM"}]}   # 夹具2 走 inj_audit 参数兜底链
espn_open = {("Phoenix Suns", "Golden State Warriors"): {"open_spread": -4.5, "spread": -4.5},
             ("Toronto Raptors", "Los Angeles Clippers"): {"open_spread": 5.5, "spread": 5.5}}

out = DR.enrich(games, ledger_day, [], rec26, {}, 14.0, inj_audit_param, espn_open)
chk("enrich-三场全部匹配", len(out) == 3)
a1, a2, a3 = out

# ---- 夹具1 断言 (fade ⭐⭐⭐) ----
chk("fade-信号", a1["sig"] == "fade")
chk("fade-三星", a1["stars"] == "⭐⭐⭐")
chk("fade-分歧-5.9", abs(a1["div"] - (-5.9)) < 0.05)
chk("fade-edge≈-0.158", a1["edge"] is not None and abs(a1["edge"] - (-0.158)) < 0.005)
chk("fade-覆盖封顶0.663", a1["cov_adj"] is not None and abs(a1["cov_adj"] - 0.663) < 0.01)
chk("fade-伤停EPM标注", "Stephen Curry[Out]5.6（EPM）" in a1["inj_txt"]
    and "Jimmy Butler III[Out]3.6（EPM）" in a1["inj_txt"])
chk("fade-DK线透传", a1["dk_open"] == -4.5 and a1["dk_cur"] == -4.5)
chk("fade-价值信号", GC.value_signal(a1) == "看低信号")

# ---- 夹具2 断言 (neutral + 参数兜底伤停) ----
chk("neutral-信号", a2["sig"] == "neutral")
chk("neutral-一星", a2["stars"] == "⭐")
chk("neutral-参数兜底伤停文本", "Tim Hardaway Jr.[Day-To-Day]0.2" in a2["inj_txt"])

# ---- 夹具3 断言 (fade_home ⭐⭐) ----
chk("看高-信号", a3["sig"] == "fade_home")
chk("看高-一星(8pp+)", a3["stars"] == "⭐")

# ---- 门禁联动 ----
chk("价值日判定", GC.is_value_day(out) is True)
ev = GC.ev_pure(0.54, 2.51)
chk("EV纯口径 0.54×2.51≈1.355", ev is not None and abs(ev - 1.355) < 0.005)
ok, why = GC.win_leg_admit(0.54, 2.51, "fade")
chk("win腿-太阳场准入", ok is True)

# ---- 汇总 ----
print(f"\n{'=' * 60}")
print(f"集成桩测试: {len(PASS)} 通过, {len(FAIL)} 失败 / 共 {len(PASS) + len(FAIL)} 项")
if FAIL:
    print("失败项:")
    for n in FAIL:
        print(f"  ✗ {n}")
    sys.exit(1)
print("全部通过 ✓")
