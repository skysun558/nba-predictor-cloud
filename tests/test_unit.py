# -*- coding: utf-8 -*-
"""NBA 宸ュ叿閾?路 鍗曞厓娴嬭瘯 (绾嚱鏁?+ 鍐荤粨鍙傛暟鎶ゆ爮)
   杩愯: python tests\\test_unit.py  (鎴栧弻鍑?璺戞祴璇?bat)
   鏃犵綉缁滀緷璧? EPM 缂撳瓨鐩稿叧鏂█鍦ㄧ紦瀛樼己澶辨椂鑷姩璺宠繃"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import nba_predict as NP
import nba_daily_report as DR
import nba_gate_core as GC
import nba_epm_fetch as EP

PASS, FAIL = [], []


def chk(name, cond):
    (PASS if cond else FAIL).append(name)


# ================================ 1. parse_injury 瑙ｆ瀽 ================================
d, p = NP.parse_injury("")
chk("injury-绌轰覆 鈫?鍙岀┖", d == {} and p == {})

d, p = NP.parse_injury("闆烽渾:3,榄旀湳:5")
chk("injury-A鏍煎紡 鐞冮槦绾?, d == {"闆烽渾": 3.0, "榄旀湳": 5.0} and p == {})

d, p = NP.parse_injury("鍕囧＋=Curry:Out;Green:Out")
chk("injury-B鏍煎紡 鐞冨憳绾?鍒嗗彿)", p.get("鍕囧＋") == [("Curry", "Out"), ("Green", "Out")] and d == {})

d, p = NP.parse_injury("鍕囧＋=Curry:Out:5.5")
chk("injury-涓夋寮?鏄惧紡鐩翠紶", p["鍕囧＋"][0] == ("Curry", "Out", 5.5))

d, p = NP.parse_injury("鍕囧＋=Curry:2.5")
chk("injury-涓ゆ寮忔暟鍊?鈫?鐩翠紶base", p["鍕囧＋"][0] == ("Curry", "Out", 2.5))

d, p = NP.parse_injury("鍕囧＋=Curry:Out,婀栦汉:1.5")
chk("injury-娣风敤 鐞冨憳绾?鐞冮槦绾?, p.get("鍕囧＋") == [("Curry", "Out")] and d.get("婀栦汉") == 1.5)

d, p = NP.parse_injury("鍕囧＋=Curry")
chk("injury-缂虹姸鎬侀粯璁ut", p["鍕囧＋"][0] == ("Curry", "Out"))

# ================================ 2. 浼ょ梾寮曟搸鍙栧€奸摼 ================================
pts, det = NP.team_injury_impact([("Curry", "Out", 5.5)])
chk("inj-鐩翠紶浼樺厛", abs(pts - 5.5) < 1e-9 and det[0][5] == "鐩翠紶")

pts, det = NP.team_injury_impact([("Totally Unknown Guy", "Out")])
chk("inj-鏈敹褰曢粯璁?.45(2026-11-10鏍″噯)", abs(pts - 0.45) < 1e-9 and det[0][5] == "榛樿" and det[0][4] is True)

pts, det = NP.team_injury_impact([("Unknown X", "Day-To-Day", 4.0)])
chk("inj-DayToDay脳0.35鍔犳潈(2026-11-10鏍″噯)", abs(pts - 1.4) < 1e-9)

pts, det = NP.team_injury_impact([("P%d" % i, "Out", 2.0) for i in range(10)])
chk("inj-鍗曢槦灏侀《8鍒?, abs(pts - 8.0) < 1e-9)

try:
    _cache = EP.load_cache(offline=True)
except Exception:
    _cache = None
if _cache:
    pts, det = NP.team_injury_impact([("Stephen Curry", "Out")])
    chk("inj-EPM涓绘簮(缂撳瓨)", det[0][5] == "EPM" and 3.5 <= det[0][2] <= 7.5)
else:
    print("  [skip] EPM 缂撳瓨涓嶅彲鐢? EPM 涓绘簮鏂█璺宠繃")

# ================================ 3. 鍙傛暟鎶ゆ爮 (2026-11-10 瑙ｅ皝, 鏍″噯鍚庡熀绾? 鍙樻洿浠嶉』鐢ㄦ埛纭) ================================
chk("鎶ゆ爮-SD_TOTAL=18.0", NP.SD_TOTAL == 18.0)
chk("鎶ゆ爮-INJ_CAP=8.0", NP.INJ_CAP == 8.0)
chk("鎶ゆ爮-UNKNOWN_PLAYER_DEFAULT=0.45", NP.UNKNOWN_PLAYER_DEFAULT == 0.45)
chk("鎶ゆ爮-STATUS_FACTOR鏍″噯鍚?, NP.STATUS_FACTOR == {
    "Out": 1.0, "Doubtful": 0.75, "Questionable": 0.30,
    "Day-To-Day": 0.35, "GameTimeDecision": 0.35})
chk("鎶ゆ爮-涓湡缂洪樀鍥犲瓙", NP.MID_TERM_DAYS == (8, 14) and NP.MID_TERM_FACTOR == 1.30)
chk("鎶ゆ爮-STATE_MODE=form", NP.STATE_MODE == "form")
chk("鎶ゆ爮-SIGMA_DEFAULT=14.0", DR.SIGMA_DEFAULT == 14.0)
chk("鎶ゆ爮-EV_LINE_BREAK=1.00", GC.EV_LINE_BREAK == 1.00)
chk("鎶ゆ爮-EV_LINE_ADMIT=1.05", GC.EV_LINE_ADMIT == 1.05)
chk("鎶ゆ爮-MIN_ODDS=1.20", GC.MIN_ODDS == 1.20)
chk("鎶ゆ爮-SPREAD_ODDS_ASSUME=1.75", GC.SPREAD_ODDS_ASSUME == 1.75)
chk("鎶ゆ爮-SIGMA_SPREAD=14.0", GC.SIGMA_SPREAD == 14.0)
chk("鎶ゆ爮-妯″瀷鐗堟湰灏佽 v1.0", NP.MODEL_VERSION == "v1.0-20261110")

# ================================ 4. gate_core 闂ㄧ閫昏緫 ================================
chk("ev-绾彛寰?0.55脳2.0=1.10", abs((GC.ev_pure(0.55, 2.0) or 0) - 1.10) < 1e-9)
chk("ev-None璧旂巼鈫扤one", GC.ev_pure(0.5, None) is None)
chk("tag-杈炬爣鏃犳爣娉?, GC.ev_tag(1.10) == "")
chk("tag-杩囦繚鏈。", "杩囦繚鏈? in GC.ev_tag(1.02))
chk("tag-璐熸湡鏈涙。", "璐熸湡鏈? in GC.ev_tag(0.90))
chk("tag-None绌轰覆", GC.ev_tag(None) == "")

chk("signal-fade鈫掔湅浣庝俊鍙?, GC.value_signal({"sig": "fade", "edge": 0.0}) == "鐪嬩綆淇″彿")
chk("signal-10pp鍒嗘", GC.value_signal({"sig": "neutral", "edge": 0.10}) == "鍒嗘10pp")
chk("signal-灏忓垎姝one", GC.value_signal({"sig": "neutral", "edge": 0.05}) is None)
chk("signal-鐪嬮珮涓嶅洜fade_home鐩存帴瑙﹀彂", GC.value_signal({"sig": "fade_home", "edge": 0.05}) is None)

ok, why = GC.win_leg_admit(0.60, 2.00, "fade")
chk("win鑵?鏍囧噯閫氳繃", ok is True and why is None)
ok, why = GC.win_leg_admit(0.60, 2.00, "fade_home")
chk("win鑵?鐪嬮珮鎷掔粷", ok is False and "鐪嬮珮" in why)
ok, why = GC.win_leg_admit(0.90, 1.10, "fade")
chk("win鑵?浣庤禂鎷掔粷", ok is False and "鏃犱环鍊? in why)
ok, why = GC.win_leg_admit(0.50, 2.00, "fade")   # 鏍″噯鍚?0.50鈫拁0.50 鈫?EV=1.00 <1.05 鎷掔粷
chk("win鑵?鏍″噯鍚?0%妗舵嫆缁?琛屼负鍙樺寲鐐?", ok is False and "<1.05" in why)
ok, why = GC.win_leg_admit(0.40, 2.00, "fade")   # 瀵圭О鏍″噯 0.40鈫?.390 鈫?EV=0.78
chk("win鑵?璐熸湡鏈涙嫆缁?, ok is False and "璐熸湡鏈? in why)
chk("win鑵?鏃犺禂鐜囨嫆缁?, GC.win_leg_admit(0.6, None, "fade")[0] is False)

chk("spread鑵?0.60脳1.75=1.05閫氳繃", GC.spread_leg_admit(0.60) is True)
chk("spread鑵?0.59鎷掔粷", GC.spread_leg_admit(0.59) is False)
chk("spread鑵?None鎷掔粷", GC.spread_leg_admit(None) is False)
chk("浠峰€兼棩-娣峰悎鍒ゅ畾", GC.is_value_day([{"sig": "neutral", "edge": 0.03},
                                         {"sig": "neutral", "edge": 0.09}]) is True)
chk("浠峰€兼棩-鍏ㄦ棤淇″彿False", GC.is_value_day([{"sig": "neutral", "edge": 0.03}]) is False)

# ================================ 4b. calib_ml P 鏄犲皠 (2026-11-10 瑙ｅ皝鏍″噯鈶? ================================
chk("calib-50-60妗垛啋0.564", abs(GC.calib_ml(0.55) - 0.564) < 1e-3)
chk("calib-60-70妗垛啋0.633", abs(GC.calib_ml(0.65) - 0.633) < 1e-3)
chk("calib-70-80妗垛啋0.750", abs(GC.calib_ml(0.75) - 0.750) < 1e-3)
chk("calib-80-90妗垛啋0.861", abs(GC.calib_ml(0.85) - 0.861) < 1e-3)
chk("calib-90-100妗垛啋0.951", abs(GC.calib_ml(0.95) - 0.951) < 1e-3)
chk("calib-涓嬬晫澶栧師鍊?, abs(GC.calib_ml(0.48) - 0.48) < 1e-9 or GC.calib_ml(0.48) < 0.5)
chk("calib-瀵圭О鎬?0.45", abs((GC.calib_ml(0.45) + GC.calib_ml(0.55)) - 1.0) < 1e-9)
chk("calib-None閫忎紶", GC.calib_ml(None) is None)
chk("calib-瓒婄晫鎴柇", 0.0 <= GC.calib_ml(1.5) <= 1.0)

# ================================ 5. 姒傜巼涓庤禂鐜囧伐鍏?================================
pa, ph = DR.fair_probs(2.0, 2.0)
chk("fair-绛夎禂瀵瑰崐", abs(pa - 0.5) < 1e-9 and abs(ph - 0.5) < 1e-9)
pa, ph = DR.fair_probs(2.47, 1.53)
chk("fair-鍘绘按褰掍竴", abs(pa + ph - 1.0) < 1e-9 and ph > pa)

chk("amer-+150鈫?.40", abs((DR._amer_prob(150) or 0) - 0.40) < 1e-9)
chk("amer--200鈫?.667", abs((DR._amer_prob(-200) or 0) - 2 / 3) < 1e-3)
chk("amer-+100鈫?.50", abs((DR._amer_prob(100) or 0) - 0.50) < 1e-9)
chk("amer-鍧忓€尖啋None", DR._amer_prob("abc") is None)

chk("phi-0=0.5", abs(NP.phi(0) - 0.5) < 1e-9)
chk("norm_cdf-1.96鈮?.975", abs(DR.norm_cdf(1.96) - 0.975) < 1e-3)

import datetime as _dt
chk("espn_date-绱у噾鏍煎紡", NP.espn_date(_dt.date(2026, 11, 2)) == "20261102")

# ================================ 6. 闃熷悕鏄犲皠瀹屾暣鎬?================================
_vals = set(DR.CN2EN.values())
chk("CN2EN-鍊奸泦鍚堟伆30闃?, len(_vals) == 30)
_missing6 = all(k in DR.CN2EN for k in ("鍥界帇", "鐏扮唺", "寮€鎷撹€?, "澶槼", "绡綉", "鍑皵鐗逛汉"))
chk("CN2EN-鍘嗗彶婕忕綉6闃熷凡琛?, _missing6)
chk("CN2EN-缂╁啓瀹归敊琛?, DR.ESPN_ABBR_FULL.get("GSW") == "Golden State Warriors"
    and DR.ESPN_ABBR_FULL.get("MIA") == "Miami Heat"
    and len(set(DR.ESPN_ABBR_FULL.values())) == 30)
chk("CN2EN-涓枃閿娊鏌?, DR.CN2EN.get("鍕囧＋") == "Golden State Warriors"
    and DR.CN2EN.get("鐑伀") == "Miami Heat"
    and DR.CN2EN.get("蹇埞") == "Los Angeles Clippers")

# ================================ 7. EPM 鍚嶅瓧瑙勮寖鍖?================================
chk("namekey-鍚庣紑鍓ョ", EP.name_key("Jimmy Butler III") == EP.name_key("jimmy butler"))
chk("namekey-鏍囩偣娓呮礂(鎾囧彿鍒犻櫎)", EP.name_key("De'Aaron Fox Jr.") == "deaaron fox")
chk("namekey-II鍚庣紑", EP.name_key("Dereck Lively II") == EP.name_key("dereck lively"))
chk("impact-璐熻础鐚埅0", EP.impact_from_epm(-3.0, 30.0) == 0.0)
chk("impact-姝ｈ础鐚叕寮?, abs((EP.impact_from_epm(3.0, 32.0) or 0) - round((3.0 + 2.0) * 32 / 48, 1)) < 1e-9)

if _cache:
    _p1 = EP.find_player(_cache, "Victor Wembanyama")
    _p2 = EP.find_player(_cache, "Wemby")
    chk("find-鍏ㄥ悕鍛戒腑", _p1 is not None)
    chk("find-鏄电О涓嶅懡涓?椤讳紶鍏ㄥ悕)", _p2 is None)

# ================================ 姹囨€?================================
print(f"\n{'=' * 60}")
print(f"鍗曞厓娴嬭瘯: {len(PASS)} 閫氳繃, {len(FAIL)} 澶辫触 / 鍏?{len(PASS) + len(FAIL)} 椤?)
if FAIL:
    print("澶辫触椤?")
    for n in FAIL:
        print(f"  鉁?{n}")
    sys.exit(1)
print("鍏ㄩ儴閫氳繃 鉁?)
