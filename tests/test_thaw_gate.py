# -*- coding: utf-8 -*-
"""解冻日门禁测试: P0/P1/P2 三项改进在 2026-11-09 前不改变任何行为, 解冻后按规则生效
   运行: python tests\\test_thaw_gate.py  (或双击 跑测试.bat)
   门禁注入: monkeypatch 模块级变量 nba_predict.FREEZE_UNTIL (_unfrozen() 调用时读取)"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import nba_predict as NP

PASS, FAIL = [], []


def chk(name, cond):
    (PASS if cond else FAIL).append(name)
    print(("  ✓ " if cond else "  ✗ ") + name)


def set_gate(unfrozen):
    """True=门禁打开(模拟解冻后), False=门禁关闭(模拟冻结期)"""
    NP.FREEZE_UNTIL = "2000-01-01" if unfrozen else "2999-12-31"


ORIG_GATE = NP.FREEZE_UNTIL
try:
    # ================================ 1. 门禁函数 ================================
    print("\n1. 解冻门禁 _unfrozen()")
    set_gate(False)
    chk("冻结期 → _unfrozen()=False", NP._unfrozen() is False)
    set_gate(True)
    chk("解冻后 → _unfrozen()=True", NP._unfrozen() is True)

    # ================================ 2. P2 状态权重周次衰减 ================================
    print("\n2. P2 recompute_state 状态权重周次衰减")

    def mini_model(last_date):
        return {"teams": ["A", "B"],
                "form_raw": {"A": [10.0, 10.0, 10.0, 10.0], "B": [-10.0]},
                "form": {}, "r_line": {"A": 0.0, "B": 0.0}, "r_cur": {},
                "elo": {"A": 0.0, "B": 0.0},
                "season_start": "2026-10-20", "last_date": last_date,
                "ewma_alpha": 0.0, "ewma_clip_threshold": 0.0}

    # 简单均值 form[A]=10 → 权重 0.4 → +4.0 (未及封顶±5); 权重 0.15 → +1.5
    set_gate(False)
    m = mini_model("2026-11-20")   # 第5周
    NP.recompute_state(m)
    chk("冻结期·第5周 → r_cur 修正仍为 0.4×10=+4.0 (冻结版行为)",
        abs(m["r_cur"]["A"] - 4.0) < 1e-9)
    set_gate(True)
    m = mini_model("2026-11-20")   # 第5周 (31天//7+1=5)
    NP.recompute_state(m)
    chk("解冻后·第5周 → r_cur 修正 0.15×10=+1.5",
        abs(m["r_cur"]["A"] - 1.5) < 1e-9)
    m = mini_model("2026-11-06")   # 第3周 (17天//7+1=3)
    NP.recompute_state(m)
    chk("解冻后·第3周 → 权重维持 0.4 → +4.0 (开季信号保鲜期内)",
        abs(m["r_cur"]["A"] - 4.0) < 1e-9)
    m = mini_model("2026-11-20"); m["season_start"] = None
    NP.recompute_state(m)
    chk("解冻后·缺 season_start → 保守不衰减 (+4.0)",
        abs(m["r_cur"]["A"] - 4.0) < 1e-9)
    set_gate(False)
    m = mini_model("2026-11-20")
    NP.recompute_state(m)
    chk("冻结期回归: A=+4.0 / B=-4.0 与解冻前逐位一致",
        abs(m["r_cur"]["A"] - 4.0) < 1e-9 and abs(m["r_cur"]["B"] + 4.0) < 1e-9)

    # ================================ 3. P1 深让分蒸汽跟随 ================================
    print("\n3. P1 get_linemove_adjustment 深让分蒸汽跟随")

    def lm_model():
        return {"linemove_data": {"game_linemove": {
            # 深让分(-9.5) + 大移(-2, 资金倒向主队)
            ("2026-11-06", "TA", "TH"): {"move": -2.0, "steam": True, "open": -7.5, "close": -9.5},
            # 浅让分(|close|=4.5) + 大移
            ("2026-11-06", "TA2", "TH2"): {"move": -2.0, "steam": True, "open": -2.5, "close": -4.5},
            # 深让分但小移(1.0)
            ("2026-11-06", "TA3", "TH3"): {"move": -1.0, "steam": True, "open": -7.0, "close": -8.0},
            # 深让分(-6.5) + 大移向客队(+3, 资金倒向客队)
            ("2026-11-06", "TA4", "TH4"): {"move": 3.0, "steam": True, "open": -9.5, "close": -6.5},
            # 深让分(-6.0) + 超大移向客队(+6 → 触发封顶)
            ("2026-11-06", "TA5", "TH5"): {"move": 6.0, "steam": True, "open": -12.0, "close": -6.0},
        }}}

    set_gate(False)
    adj, _, desc, applied = NP.get_linemove_adjustment(lm_model(), "TA", "TH", "2026-11-06")
    chk("冻结期·深让分大移 → applied=False", applied is False)
    chk("冻结期·数值=解冻后拟采用值(+1.0, 供台账 A/B 复盘)", abs(adj - 1.0) < 1e-9)

    set_gate(True)
    adj, _, desc, applied = NP.get_linemove_adjustment(lm_model(), "TA", "TH", "2026-11-06")
    chk("解冻后·资金加注主队 → margin_adj=+1.0 (跟随蒸汽)", applied is True and abs(adj - 1.0) < 1e-9)
    _, _, _, applied = NP.get_linemove_adjustment(lm_model(), "TA2", "TH2", "2026-11-06")
    chk("解冻后·浅让分(|线|<5) → 不计入 (诊断: 浅盘无信号)", applied is False)
    _, _, _, applied = NP.get_linemove_adjustment(lm_model(), "TA3", "TH3", "2026-11-06")
    chk("解冻后·小移(|move|<1.5) → 不计入", applied is False)
    adj, _, _, applied = NP.get_linemove_adjustment(lm_model(), "TA4", "TH4", "2026-11-06")
    chk("解冻后·资金加注客队 → margin_adj=-1.5 (方向跟随)", applied is True and abs(adj + 1.5) < 1e-9)
    adj, _, _, applied = NP.get_linemove_adjustment(lm_model(), "TA5", "TH5", "2026-11-06")
    chk("解冻后·超大移 6 分 → 封顶 -2.0", applied is True and abs(adj + 2.0) < 1e-9)
    adj, _, desc, applied = NP.get_linemove_adjustment({"linemove_data": {}}, "TA", "TH", "2026-11-06")
    chk("无线移数据 → 全零且不触发", applied is False and adj == 0.0)

    # ================================ 4. P1 predict 计入 margin ================================
    print("\n4. P1 predict() margin 计入验证")

    def pred_model(a="TA", h="TH"):
        return {"teams": [a, h], "r_cur": {a: 0.0, h: 0.0},
                "r_line": {a: 0.0, h: 0.0}, "HCA": 2.0, "sd": 14.0,
                "mu": 220.0, "o": {a: 0.0, h: 0.0}, "d": {a: 0.0, h: 0.0},
                "B_REST": 0.21, "B_B2B": 2.35, "B_TRAVEL": 0.18,
                "last_game": {}, "last_venue": {},
                "linemove_data": lm_model()["linemove_data"]}

    gd = datetime.date(2026, 11, 6)
    set_gate(False)
    r = NP.predict("TA", "TH", pred_model(), date=gd)
    chk("冻结期·margin = 2.0 (纯 HCA, 线移不加分, 冻结版行为)",
        abs(r["margin"] - 2.0) < 1e-9 and r["lm_applied"] is False)
    set_gate(True)
    r = NP.predict("TA", "TH", pred_model(), date=gd)
    chk("解冻后·margin = 2.0 + 1.0(蒸汽) = 3.0",
        abs(r["margin"] - 3.0) < 1e-9 and r["lm_applied"] is True)
    r = NP.predict("TA2", "TH2", pred_model("TA2", "TH2"), date=gd)
    chk("解冻后·浅让分场 margin 不变 (2.0)", abs(r["margin"] - 2.0) < 1e-9)

    # ================================ 5. P0 市场线查询优先级 ================================
    print("\n5. P0 _patch_market_lines 优先级 (odds_history 最晚快照 > 台账 14:00 线)")

    rows = [("Utah Jazz", "Dallas Mavericks", 100, 110)]
    led = {("2026-11-05", "Utah Jazz", "Dallas Mavericks"): -7.5}
    oh = [
        {"game_date": "2026-11-05", "away": "Utah Jazz", "home": "Dallas Mavericks",
         "ts": "2026-11-05T14:00:00", "spread": -7.5},
        {"game_date": "2026-11-05", "away": "Utah Jazz", "home": "Dallas Mavericks",
         "ts": "2026-11-06T06:30:00", "spread": -6.5},
    ]
    out = NP._patch_market_lines("2026-11-05", rows, led, oh)
    chk("有快照 → 取最晚快照 -6.5 (≈收盘)", out[("Utah Jazz", "Dallas Mavericks")] == -6.5)
    out = NP._patch_market_lines("2026-11-05", rows, led, [])
    chk("无快照 → 台账兜底 -7.5", out[("Utah Jazz", "Dallas Mavericks")] == -7.5)
    out = NP._patch_market_lines("2026-11-05", rows, {}, [])
    chk("两者皆无 → 不在返回值 (调用方退回 r_line 口径)",
        ("Utah Jazz", "Dallas Mavericks") not in out)
    out = NP._patch_market_lines("2026-11-04", rows, led, oh)
    chk("日期不匹配 → 空", len(out) == 0)

    # ================================ 6. P0 patch_model_espn 口径切换 ================================
    print("\n6. P0 patch_model_espn 离线集成 (ESPN 空响应 + 台账兜底路径)")

    fake_ledger = [{
        "game_date": "2026-11-05", "away": "Utah Jazz", "home": "Dallas Mavericks",
        "scored": True, "actual_margin": 5, "mkt_spread": -7.5,
    }]
    fake_odds = [{
        "game_date": "2026-11-05", "away": "Utah Jazz", "home": "Dallas Mavericks",
        "ts": "2026-11-05T22:00:00", "spread": -8.0,
    }]

    def patch_model():
        return {"teams": ["Utah Jazz", "Dallas Mavericks"],
                "r_line": {"Utah Jazz": 0.0, "Dallas Mavericks": 0.0},
                "r_cur": {"Utah Jazz": 0.0, "Dallas Mavericks": 0.0},
                "rec": {"Utah Jazz": [0, 0], "Dallas Mavericks": [0, 0]},
                "form": {}, "form_raw": {},
                "elo": {"Utah Jazz": 0.0, "Dallas Mavericks": 0.0},
                "last_game": {}, "last_venue": {}, "last_date": "",
                "HCA": 2.0, "ewma_alpha": 0.0, "ewma_clip_threshold": 0.0,
                "season_start": "2026-10-20"}

    orig_sb, orig_led, orig_oh = NP.espn_scoreboard, NP.load_ledger, NP._load_odds_history_rows
    NP.espn_scoreboard = lambda ds: []                      # 模拟 ESPN 空响应 → 台账兜底
    NP.load_ledger = lambda: list(fake_ledger)
    NP._load_odds_history_rows = lambda: list(fake_odds)
    try:
        set_gate(False)
        m = patch_model()
        NP.patch_model_espn(m, datetime.date(2026, 11, 6), days=2)
        chk("冻结期·超盘口基准 = r_line差+HCA = +2.0 → ovh = 5-2 = +3.0",
            m["form_raw"]["Dallas Mavericks"] == [3.0])
        set_gate(True)
        m = patch_model()
        NP.patch_model_espn(m, datetime.date(2026, 11, 6), days=2)
        chk("解冻后·基准 = 真实线 8.0 → ovh = 5-8 = -3.0 (口径已切换)",
            m["form_raw"]["Dallas Mavericks"] == [-3.0])
        chk("解冻后·P0 审计字段: mkt=1, fallback=0",
            m.get("_patch_p0") == {"mkt": 1, "fallback": 0})
        chk("解冻后·客队 form_raw = -ovh = +3.0 (对称)",
            m["form_raw"]["Utah Jazz"] == [3.0])
    finally:
        NP.espn_scoreboard, NP.load_ledger, NP._load_odds_history_rows = orig_sb, orig_led, orig_oh

    # ================================ 7. 回归保护: 解冻前行为与冻结版逐位一致 ================================
    print("\n7. 冻结期回归保护")
    set_gate(False)
    r1 = NP.predict("TA", "TH", pred_model(), date=gd)
    set_gate(False)
    r2 = NP.predict("TA", "TH", pred_model(), date=gd)
    chk("冻结期两次预测 margin/p 完全一致 (确定性)",
        r1["margin"] == r2["margin"] and r1["p"] == r2["p"])
    chk("冻结期线移仅展示: lm_margin_adj 有值但 lm_applied=False",
        abs(r1["lm_margin_adj"] - 1.0) < 1e-9 and r1["lm_applied"] is False)

finally:
    NP.FREEZE_UNTIL = ORIG_GATE

# ================================ 汇总 ================================
print("\n" + "=" * 60)
print(f"解冻门禁测试: {len(PASS)} 通过, {len(FAIL)} 失败 / 共 {len(PASS) + len(FAIL)} 项")
if FAIL:
    print("失败项: " + "; ".join(FAIL))
    sys.exit(1)
print("全部通过 ✓ — P0/P1/P2 冻结期零行为漂移, 解冻后按规则生效")
