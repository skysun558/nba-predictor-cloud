# -*- coding: utf-8 -*-
"""NBA 工具链 · 单元测试 (纯函数 + 冻结参数护栏)
   运行: python tests\\test_unit.py  (或双击 跑测试.bat)
   无网络依赖; EPM 缓存相关断言在缓存缺失时自动跳过"""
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


# ================================ 1. parse_injury 解析 ================================
d, p = NP.parse_injury("")
chk("injury-空串 → 双空", d == {} and p == {})

d, p = NP.parse_injury("雷霆:3,魔术:5")
chk("injury-A格式 球队级", d == {"雷霆": 3.0, "魔术": 5.0} and p == {})

d, p = NP.parse_injury("勇士=Curry:Out;Green:Out")
chk("injury-B格式 球员级(分号)", p.get("勇士") == [("Curry", "Out"), ("Green", "Out")] and d == {})

d, p = NP.parse_injury("勇士=Curry:Out:5.5")
chk("injury-三段式 显式直传", p["勇士"][0] == ("Curry", "Out", 5.5))

d, p = NP.parse_injury("勇士=Curry:2.5")
chk("injury-两段式数值 → 直传base", p["勇士"][0] == ("Curry", "Out", 2.5))

d, p = NP.parse_injury("勇士=Curry:Out,湖人:1.5")
chk("injury-混用 球员级+球队级", p.get("勇士") == [("Curry", "Out")] and d.get("湖人") == 1.5)

d, p = NP.parse_injury("勇士=Curry")
chk("injury-缺状态默认Out", p["勇士"][0] == ("Curry", "Out"))

# ================================ 2. 伤病引擎取值链 ================================
pts, det = NP.team_injury_impact([("Curry", "Out", 5.5)])
chk("inj-直传优先", abs(pts - 5.5) < 1e-9 and det[0][5] == "直传")

pts, det = NP.team_injury_impact([("Totally Unknown Guy", "Out")])
chk("inj-未收录默认0.45(2026-11-10校准)", abs(pts - 0.45) < 1e-9 and det[0][5] == "默认" and det[0][4] is True)

pts, det = NP.team_injury_impact([("Unknown X", "Day-To-Day", 4.0)])
chk("inj-DayToDay×0.35加权(2026-11-10校准)", abs(pts - 1.4) < 1e-9)

pts, det = NP.team_injury_impact([("P%d" % i, "Out", 2.0) for i in range(10)])
chk("inj-单队封顶8分", abs(pts - 8.0) < 1e-9)

try:
    _cache = EP.load_cache(offline=True)
except Exception:
    _cache = None
if _cache:
    pts, det = NP.team_injury_impact([("Stephen Curry", "Out")])
    chk("inj-EPM主源(缓存)", det[0][5] == "EPM" and 3.5 <= det[0][2] <= 7.5)
else:
    print("  [skip] EPM 缓存不可用, EPM 主源断言跳过")

# ================================ 3. 参数护栏 (2026-11-10 解封, 校准后基线; 变更仍须用户确认) ================================
chk("护栏-SD_TOTAL=18.0", NP.SD_TOTAL == 18.0)
chk("护栏-INJ_CAP=8.0", NP.INJ_CAP == 8.0)
chk("护栏-UNKNOWN_PLAYER_DEFAULT=0.45", NP.UNKNOWN_PLAYER_DEFAULT == 0.45)
chk("护栏-STATUS_FACTOR校准后", NP.STATUS_FACTOR == {
    "Out": 1.0, "Doubtful": 0.75, "Questionable": 0.30,
    "Day-To-Day": 0.35, "GameTimeDecision": 0.35})
chk("护栏-中期缺阵因子", NP.MID_TERM_DAYS == (8, 14) and NP.MID_TERM_FACTOR == 1.30)
chk("护栏-STATE_MODE=form", NP.STATE_MODE == "form")
chk("护栏-SIGMA_DEFAULT=14.0", DR.SIGMA_DEFAULT == 14.0)
chk("护栏-EV_LINE_BREAK=1.00", GC.EV_LINE_BREAK == 1.00)
chk("护栏-EV_LINE_ADMIT=1.05", GC.EV_LINE_ADMIT == 1.05)
chk("护栏-MIN_ODDS=1.20", GC.MIN_ODDS == 1.20)
chk("护栏-SPREAD_ODDS_ASSUME=1.75", GC.SPREAD_ODDS_ASSUME == 1.75)
chk("护栏-SIGMA_SPREAD=14.0", GC.SIGMA_SPREAD == 14.0)
chk("护栏-模型版本封装 v1.0", NP.MODEL_VERSION == "v1.0-20261110")

# ================================ 4. gate_core 门禁逻辑 ================================
chk("ev-纯口径 0.55×2.0=1.10", abs((GC.ev_pure(0.55, 2.0) or 0) - 1.10) < 1e-9)
chk("ev-None赔率→None", GC.ev_pure(0.5, None) is None)
chk("tag-达标无标注", GC.ev_tag(1.10) == "")
chk("tag-过保本档", "过保本" in GC.ev_tag(1.02))
chk("tag-负期望档", "负期望" in GC.ev_tag(0.90))
chk("tag-None空串", GC.ev_tag(None) == "")

chk("signal-fade→看低信号", GC.value_signal({"sig": "fade", "edge": 0.0}) == "看低信号")
chk("signal-10pp分歧", GC.value_signal({"sig": "neutral", "edge": 0.10}) == "分歧10pp")
chk("signal-小分歧None", GC.value_signal({"sig": "neutral", "edge": 0.05}) is None)
chk("signal-看高不因fade_home直接触发", GC.value_signal({"sig": "fade_home", "edge": 0.05}) is None)

ok, why = GC.win_leg_admit(0.60, 2.00, "fade")
chk("win腿-标准通过", ok is True and why is None)
ok, why = GC.win_leg_admit(0.60, 2.00, "fade_home")
chk("win腿-看高拒绝", ok is False and "看高" in why)
ok, why = GC.win_leg_admit(0.90, 1.10, "fade")
chk("win腿-低赔拒绝", ok is False and "无价值" in why)
ok, why = GC.win_leg_admit(0.50, 2.00, "fade")   # 校准后 0.50→~0.50 → EV=1.00 <1.05 拒绝
chk("win腿-校准后50%桶拒绝(行为变化点)", ok is False and "<1.05" in why)
ok, why = GC.win_leg_admit(0.40, 2.00, "fade")   # 对称校准 0.40→0.390 → EV=0.78
chk("win腿-负期望拒绝", ok is False and "负期望" in why)
chk("win腿-无赔率拒绝", GC.win_leg_admit(0.6, None, "fade")[0] is False)

chk("spread腿-0.60×1.75=1.05通过", GC.spread_leg_admit(0.60) is True)
chk("spread腿-0.59拒绝", GC.spread_leg_admit(0.59) is False)
chk("spread腿-None拒绝", GC.spread_leg_admit(None) is False)
chk("价值日-混合判定", GC.is_value_day([{"sig": "neutral", "edge": 0.03},
                                         {"sig": "neutral", "edge": 0.09}]) is True)
chk("价值日-全无信号False", GC.is_value_day([{"sig": "neutral", "edge": 0.03}]) is False)

# ================================ 4b. calib_ml P 映射 (2026-11-10 解封校准②) ================================
chk("calib-50-60桶→0.564", abs(GC.calib_ml(0.55) - 0.564) < 1e-3)
chk("calib-60-70桶→0.633", abs(GC.calib_ml(0.65) - 0.633) < 1e-3)
chk("calib-70-80桶→0.750", abs(GC.calib_ml(0.75) - 0.750) < 1e-3)
chk("calib-80-90桶→0.861", abs(GC.calib_ml(0.85) - 0.861) < 1e-3)
chk("calib-90-100桶→0.951", abs(GC.calib_ml(0.95) - 0.951) < 1e-3)
chk("calib-下界外原值", abs(GC.calib_ml(0.48) - 0.48) < 1e-9 or GC.calib_ml(0.48) < 0.5)
chk("calib-对称性 0.45", abs((GC.calib_ml(0.45) + GC.calib_ml(0.55)) - 1.0) < 1e-9)
chk("calib-None透传", GC.calib_ml(None) is None)
chk("calib-越界截断", 0.0 <= GC.calib_ml(1.5) <= 1.0)

# ================================ 5. 概率与赔率工具 ================================
pa, ph = DR.fair_probs(2.0, 2.0)
chk("fair-等赔对半", abs(pa - 0.5) < 1e-9 and abs(ph - 0.5) < 1e-9)
pa, ph = DR.fair_probs(2.47, 1.53)
chk("fair-去水归一", abs(pa + ph - 1.0) < 1e-9 and ph > pa)

chk("amer-+150→0.40", abs((DR._amer_prob(150) or 0) - 0.40) < 1e-9)
chk("amer--200→0.667", abs((DR._amer_prob(-200) or 0) - 2 / 3) < 1e-3)
chk("amer-+100→0.50", abs((DR._amer_prob(100) or 0) - 0.50) < 1e-9)
chk("amer-坏值→None", DR._amer_prob("abc") is None)

chk("phi-0=0.5", abs(NP.phi(0) - 0.5) < 1e-9)
chk("norm_cdf-1.96≈0.975", abs(DR.norm_cdf(1.96) - 0.975) < 1e-3)

import datetime as _dt
chk("espn_date-紧凑格式", NP.espn_date(_dt.date(2026, 11, 2)) == "20261102")

# ================================ 6. 队名映射完整性 ================================
_vals = set(DR.CN2EN.values())
chk("CN2EN-值集合恰30队", len(_vals) == 30)
_missing6 = all(k in DR.CN2EN for k in ("国王", "灰熊", "开拓者", "太阳", "篮网", "凯尔特人"))
chk("CN2EN-历史漏网6队已补", _missing6)
chk("CN2EN-缩写容错表", DR.ESPN_ABBR_FULL.get("GSW") == "Golden State Warriors"
    and DR.ESPN_ABBR_FULL.get("MIA") == "Miami Heat"
    and len(set(DR.ESPN_ABBR_FULL.values())) == 30)
chk("CN2EN-中文键抽查", DR.CN2EN.get("勇士") == "Golden State Warriors"
    and DR.CN2EN.get("热火") == "Miami Heat"
    and DR.CN2EN.get("快船") == "Los Angeles Clippers")

# ================================ 7. EPM 名字规范化 ================================
chk("namekey-后缀剥离", EP.name_key("Jimmy Butler III") == EP.name_key("jimmy butler"))
chk("namekey-标点清洗(撇号删除)", EP.name_key("De'Aaron Fox Jr.") == "deaaron fox")
chk("namekey-II后缀", EP.name_key("Dereck Lively II") == EP.name_key("dereck lively"))
chk("impact-负贡献截0", EP.impact_from_epm(-3.0, 30.0) == 0.0)
chk("impact-正贡献公式", abs((EP.impact_from_epm(3.0, 32.0) or 0) - round((3.0 + 2.0) * 32 / 48, 1)) < 1e-9)

if _cache:
    _p1 = EP.find_player(_cache, "Victor Wembanyama")
    _p2 = EP.find_player(_cache, "Wemby")
    chk("find-全名命中", _p1 is not None)
    chk("find-昵称不命中(须传全名)", _p2 is None)

# ================================ 汇总 ================================
print(f"\n{'=' * 60}")
print(f"单元测试: {len(PASS)} 通过, {len(FAIL)} 失败 / 共 {len(PASS) + len(FAIL)} 项")
if FAIL:
    print("失败项:")
    for n in FAIL:
        print(f"  ✗ {n}")
    sys.exit(1)
print("全部通过 ✓")
