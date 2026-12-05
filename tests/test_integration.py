# -*- coding: utf-8 -*-
"""NBA 宸ュ叿閾?路 闆嗘垚妗╂祴璇?(enrich 淇″彿/鏄熺骇/浼ゅ仠灞曠ず灞?
   enrich() 鍏ㄥ弬鏁板寲杈撳叆, 鏃犵綉缁? 鐢ㄤ粖鏃ョ湡瀹炲彛寰勬暟瀛楁瀯閫犲す鍏?
   (澶槼@鍕囧＋ fade 猸愨瓙猸?鍦?= 2026-11-02 绠€鎶ュ疄娴嬮敋鐐?"""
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


# ---- 澶瑰叿 1: 澶槼@鍕囧＋ fade 猸愨瓙猸?(浠婃棩绠€鎶ュ疄娴嬫暟瀛? ----
g1 = {"num": "鍛ㄤ竴316", "date": "2026-11-03", "src": "jingcai",
      "home_cn": "鍕囧＋", "away_cn": "澶槼",
      "rangfen": -4.5, "yszf": 228.5, "odds_away": 2.47, "odds_home": 1.53}
led1 = {"game_date": "2026-11-02", "home": "Golden State Warriors", "away": "Phoenix Suns",
        "margin": -1.4, "p_home": 46.0, "total": 226, "mkt_total": 228.5,
        "inj_audit": {
            "away": [{"player": "Mark Williams", "status": "Out", "pts": 0.6, "src": "EPM"}],
            "home": [{"player": "Stephen Curry", "status": "Out", "pts": 5.6, "src": "EPM"},
                     {"player": "Jimmy Butler III", "status": "Out", "pts": 3.6, "src": "EPM"}]},
        "pick": False, "pick_dir": ""}

# ---- 澶瑰叿 2: neutral 鍦?(灏忓垎姝? ----
g2 = {"num": "鍛ㄤ竴998", "date": "2026-11-03", "src": "jingcai",
      "home_cn": "婀栦汉", "away_cn": "鐑伀",
      "rangfen": -1.5, "yszf": 238.5, "odds_away": 2.06, "odds_home": 1.74}
led2 = {"game_date": "2026-11-02", "home": "Los Angeles Lakers", "away": "Miami Heat",
        "margin": 2.0, "p_home": 52.0, "total": 236, "mkt_total": 238.5, "pick": False}

# ---- 澶瑰叿 3: fade_home 鐪嬮珮 猸愨瓙 鍦?(8pp+ 鍒嗘) ----
g3 = {"num": "鍛ㄤ竴997", "date": "2026-11-03", "src": "jingcai",
      "home_cn": "蹇埞", "away_cn": "鐚涢緳",
      "rangfen": 5.5, "yszf": 221.5, "odds_away": 1.48, "odds_home": 2.55}
led3 = {"game_date": "2026-11-02", "home": "Los Angeles Clippers", "away": "Toronto Raptors",
        "margin": 2.9, "p_home": 58.0, "total": 219, "mkt_total": 221.5, "pick": False}

games = [g1, g2, g3]
ledger_day = [led1, led2, led3]
rec26 = {"Phoenix Suns": [1, 3, -50], "Golden State Warriors": [4, 3, 20],
         "Miami Heat": [2, 4, -19], "Los Angeles Lakers": [5, 2, 37],
         "Toronto Raptors": [3, 3, 47], "Los Angeles Clippers": [1, 5, -44]}
inj_audit_param = {"Miami Heat": [{"player": "Tim Hardaway Jr.", "status": "Day-To-Day",
                                   "pts": 0.2, "src": "EPM"}]}   # 澶瑰叿2 璧?inj_audit 鍙傛暟鍏滃簳閾?
espn_open = {("Phoenix Suns", "Golden State Warriors"): {"open_spread": -4.5, "spread": -4.5},
             ("Toronto Raptors", "Los Angeles Clippers"): {"open_spread": 5.5, "spread": 5.5}}

out = DR.enrich(games, ledger_day, [], rec26, {}, 14.0, inj_audit_param, espn_open)
chk("enrich-涓夊満鍏ㄩ儴鍖归厤", len(out) == 3)
a1, a2, a3 = out

# ---- 澶瑰叿1 鏂█ (fade 猸愨瓙猸? ----
chk("fade-淇″彿", a1["sig"] == "fade")
chk("fade-涓夋槦", a1["stars"] == "猸愨瓙猸?)
chk("fade-鍒嗘-5.9", abs(a1["div"] - (-5.9)) < 0.05)
chk("fade-edge鈮?0.158", a1["edge"] is not None and abs(a1["edge"] - (-0.158)) < 0.005)
chk("fade-瑕嗙洊灏侀《0.663", a1["cov_adj"] is not None and abs(a1["cov_adj"] - 0.663) < 0.01)
chk("fade-浼ゅ仠EPM鏍囨敞", "Stephen Curry[Out]5.6锛圗PM锛? in a1["inj_txt"]
    and "Jimmy Butler III[Out]3.6锛圗PM锛? in a1["inj_txt"])
chk("fade-DK绾块€忎紶", a1["dk_open"] == -4.5 and a1["dk_cur"] == -4.5)
chk("fade-浠峰€间俊鍙?, GC.value_signal(a1) == "鐪嬩綆淇″彿")

# ---- 澶瑰叿2 鏂█ (neutral + 鍙傛暟鍏滃簳浼ゅ仠) ----
chk("neutral-淇″彿", a2["sig"] == "neutral")
chk("neutral-涓€鏄?, a2["stars"] == "猸?)
chk("neutral-鍙傛暟鍏滃簳浼ゅ仠鏂囨湰", "Tim Hardaway Jr.[Day-To-Day]0.2" in a2["inj_txt"])

# ---- 澶瑰叿3 鏂█ (fade_home 猸愨瓙) ----
chk("鐪嬮珮-淇″彿", a3["sig"] == "fade_home")
chk("鐪嬮珮-涓€鏄?8pp+)", a3["stars"] == "猸?)

# ---- 闂ㄧ鑱斿姩 ----
chk("浠峰€兼棩鍒ゅ畾", GC.is_value_day(out) is True)
ev = GC.ev_pure(0.54, 2.51)
chk("EV绾彛寰?0.54脳2.51鈮?.355", ev is not None and abs(ev - 1.355) < 0.005)
ok, why = GC.win_leg_admit(0.54, 2.51, "fade")
chk("win鑵?澶槼鍦哄噯鍏?, ok is True)

# ---- 姹囨€?----
print(f"\n{'=' * 60}")
print(f"闆嗘垚妗╂祴璇? {len(PASS)} 閫氳繃, {len(FAIL)} 澶辫触 / 鍏?{len(PASS) + len(FAIL)} 椤?)
if FAIL:
    print("澶辫触椤?")
    for n in FAIL:
        print(f"  鉁?{n}")
    sys.exit(1)
print("鍏ㄩ儴閫氳繃 鉁?)
