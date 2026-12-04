# -*- coding: utf-8 -*-
"""
nba_gate_core.py — 盈利门禁共享核心 (Gate Core · 单一事实源)
================================================================
2026-10-29 抽取: 信号判定 / EV 计算 / 准入线在 nba_daily_report.py、
nba_value_gate.py、gate_backtest.py 三处各写一份, 连续两轮评审都栽在
"改了 A 漏了 B" 式双头不一致 (1.05 乘子/⭐⭐⭐ 触发/%opp 格式化)。
本模块把这些规则单点定义, 三个脚本只 import —— 一处修改处处生效。

口径契约 (2026-10-29 评审定稿, 不得单脚本私改):
  · EV = 模型概率 × 赔率, 纯口径, 不乘任何方向信心系数
    (方向可靠性如 "fade 子集回测 76%" 仅作展示, 不进 EV)
  · 准入线 EV ≥ 1.05: 1.00 是数学保本线(含抽水, 因 odds 已被 vig 压低),
    1.05 留 ~3pp 模型校准误差缓冲
  · 价值信号 = 看低(fade) 或 |模型-机构| ≥ 8pp; ⭐星级是模型自评,
    非独立证据, 永不作价值信号源 (防自循环)
  · 让分赔率假设 1.75 = 保守假设 (真实竞彩约 1.85~1.95, 低估=更严)
  · 让分覆盖封顶/折扣等展示系数见 GATE_* 常量
"""

# ---------------------------------------------------------------- 准则常量
EV_LINE_BREAK = 1.00        # 数学保本线 (展示用: 过保本但未达准入线的中间档)
EV_LINE_ADMIT = 1.05        # 准入线: 留 ~3pp 校准误差缓冲
MIN_ODDS = 1.20             # 赔率低于此 = 无投注价值 (用户口径)
SPREAD_ODDS_ASSUME = 1.75   # 让分赔率保守假设 (真实约 1.85~1.95)
SIGMA_SPREAD = 14.0         # 让分覆盖概率的 σ (HF 实测 13.91)


def value_signal(x):
    """场级价值信号 → 文本 或 None
    x 需含: sig ("fade"/"fade_home"/"neutral")、edge (模型-机构, 主队视角, pp 小数)
    信号 = 看低 或 |edge|≥8pp; ⭐星级不作信号源 (模型自评防自循环)"""
    if x["sig"] == "fade":
        return "看低信号"
    if x["edge"] is not None and abs(x["edge"]) >= 0.08:
        return f"分歧{round(abs(x['edge']) * 100)}pp"
    return None


def is_value_day(rows):
    """价值日判定: 任一场有信号 → True"""
    return any(value_signal(x) for x in rows)


def ev_pure(p, odds):
    """纯口径 EV = 概率 × 赔率 (无任何乘子; None odds → None)"""
    return p * odds if odds else None


# ---- 2026-11-10 解封校准 (用户批准“全部现在做”): 独赢胜率 P 映射 (实盘置信度分桶, 99 场) ----
# 口径: live_buckets = 模型主队胜率 p_home 分桶 vs 主队实际胜率 (对账侧), 呈锯齿偏差:
#   50-60%: 35/52(67%, 模型低估) / 60-70%: 11/20(55%, 高估) / 70-80%: 9/12(75%, 准)
#   80-90%: 13/14(93%, 低估) / 90-100%: 1/1
# 校准值 = n 加权收缩: cal = w*actual + (1-w)*桶中值, w = n/(n+30) (小样本自动靠回名义值防过拟合);
# 5 桶中仅 50-60 桶偏差 >2σ 显著 (n=52, SE≈6.5pp), 其余桶收缩后靠近名义值。
# σ 侧不动 (HF n=2775 让分残差 13.90 vs 模型 14.0 容差内)。应用点: 独赢腿 EV (门禁/简报/回测);
# 模型内部 p_home (信号/分歧/覆盖计算) 保持原口径不变。200 场复检。
P_CAL_BUCKETS = [  # (p_home 下沿, 上沿, 校准后主队胜率)
    (0.50, 0.60, 0.627), (0.60, 0.70, 0.610), (0.70, 0.80, 0.750),
    (0.80, 0.90, 0.874), (0.90, 1.00, 0.952),
]


def calib_ml(p):
    """独赢胜率分桶校准 (纯函数): p<0.5 时对称 1-cal(1-p); 无匹配桶原值返回"""
    if p is None:
        return p
    p = min(max(float(p), 0.0), 1.0)
    if p < 0.50:
        return 1.0 - calib_ml(1.0 - p)
    for lo, hi, cal in P_CAL_BUCKETS:
        if lo <= p <= hi:
            return cal
    return p


def ev_tag(ev):
    """EV 三档标注 (简报/门禁共用)"""
    if ev is None:
        return ""
    if ev >= EV_LINE_ADMIT:
        return ""
    if ev >= EV_LINE_BREAK:
        return f" ⚠️过保本但未达准入线{EV_LINE_ADMIT}"
    return " ⚠️负期望仅参考"


def win_leg_admit(p, odds, sig):
    """独赢腿准入 (B 准则) → (是否准入, 拒绝原因文本)
    条件: 价值信号已由调用方判定; 非看高; 赔率≥1.20; EV≥1.05
    2026-11-10: EV 概率改用 calib_ml 校准口径 (P 映射解封校准, 见上方注)
    ⑤ 看高单腿准入复核留档 (2026-11-10, n=24 实盘): 看高覆盖 14/24(58%),
    ×0.75×1.75 = 0.77 << 1.05 → 看高让分腿已被 spread 准入结构性排除;
    看高独赢腿被下方 fade_home 分支拒绝 → 规则已自洽闭合, 维持现状, 200 场复检"""
    if sig == "fade_home":
        return False, "看高方向(方差非价值)"
    if odds is None:
        return False, "无独赢赔率(ESPN兜底线)"
    if odds < MIN_ODDS:
        return False, f"赔率{odds:.2f}<{MIN_ODDS}(无价值)"
    ev = ev_pure(calib_ml(p), odds)
    if ev is not None and ev < EV_LINE_ADMIT:
        if ev >= EV_LINE_BREAK:
            return False, f"EV={ev:.2f}过保本但<{EV_LINE_ADMIT}(缓冲不足)"
        return False, f"EV={ev:.2f}<1.0(负期望)"
    return True, None


def spread_leg_admit(cov_adj):
    """让分腿准入 (C 准则): 覆盖概率 × 1.75 ≥ 1.05"""
    return cov_adj is not None and cov_adj * SPREAD_ODDS_ASSUME >= EV_LINE_ADMIT
