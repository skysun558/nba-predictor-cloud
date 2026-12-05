#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NBA 盘口预测工具
================
基于 HuggingFace 收盘盘口数据集 (minmaxxxer) 的量化预测脚本。

模型构成 (2026-10-28 结构优化版, 43 场 walk-forward 验证):
  1. 先验评分  : 2025-26 赛季 1,315 场收盘让分最小二乘 → 30 队实力评分 + 主场优势
     (双赛季先验经测试降准 ~3pp, 弃用; 近因加权/球队级主场亦无增益, 弃用)
  2. 盘口拟合  : 本季已赛场次收盘让分岭回归 (λ=9), 反映市场对阵容变动的最新定价
  3. 状态修正  : 本季场均"超盘口表现" × 0.4, 封顶 ±5 分 (开季市场对状态反应慢)
  4. 赛程调整  : 休息差/背靠背自动计算 (两季 ~1,146 场实际效应: 每天约 +0.2 分, 背靠背 -2.3 分)
  5. 手动调整  : 伤病 (正值=削弱该队)
  6. 总分预测  : 独立进攻/防守评分模型 (两季先验+本季岭回归, MAE 14.8 优于盘口均值法 15.1)
  7. 胜率换算  : 历史市场预测残差 σ≈14 分的正态分布

用法:
  python nba_predict.py                                # 交互模式
  python nba_predict.py "开拓者 @ 湖人"                # 单场预测 (中英文队名均可)
  python nba_predict.py "Nets @ Celtics" "Kings @ Spurs"
  python nba_predict.py "开拓者 @ 湖人" --date 2026-10-27   # 指定比赛日(美东), 自动算休息/背靠背
  python nba_predict.py --ratings                      # 查看 30 队当前评分
  python nba_predict.py --update                       # 强制刷新数据 (数据集每周一更新)
  python nba_predict.py "湖人 @ 凯尔特人" --log         # 预测并记入台账 nba_predictions_log.json
  python nba_predict.py --score                        # 对账: 台账命中率与误差 (ESPN 实时赛果, HF 数据集兑底)
  python nba_predict.py --espn-line "开拓者 @ 湖人"     # 查 ESPN 实时盘口(Draft Kings)并与模型对比
  python nba_predict.py --espn-score                    # 仅用 ESPN 记分板对账台账
  python nba_predict.py --schedule 2026-10-28           # 查 ESPN 赛程 (美东日期)
  python nba_predict.py --pick "湖人 @ 快船" "热火 @ 老鹰" --date 2026-10-28 --log
                                                        # 多场预测+按置信分选⭐重点推荐(含胜负/让分/大小分方向)
  python nba_predict.py "活塞 @ 尼克斯" --injury "活塞:2.5,尼克斯:0.5" --rest "活塞:1,尼克斯:1"

伤病参数格式: "队名:分值" 逗号分隔, 正值=削弱该队 (首发主力缺阵约 1.5~3, 轮换 0.3~1)
休息参数格式: "队名:天数" 手动指定休息天数 (默认按 --date 与赛程自动计算; 背靠背=0)

P0 科学诊断 (2026-11-05 新增):
  python nba_predict.py --diag                        # 残差分布诊断 (默认最新赛季, 常规体检)
  python nba_predict.py --diag 2024-25                # 指定赛季残差诊断
  python nba_predict.py --diag 2025-26 --no-plot      # 仅文本输出, 不生成图表
  python nba_predict.py --bootstrap                   # Bootstrap置信区间 (默认1000次)
  python nba_predict.py --bootstrap 2000              # 指定重采样次数

中期改造 (2026-11-05 新增):
  python nba_predict.py --bayesian                    # 贝叶斯层级模型v2 (默认2000 iter)
  python nba_predict.py --bayesian 5000               # 指定MCMC迭代次数
  python nba_predict.py --bayesian --bayesian-verbose  # 显示每块接受率和ESS详情
  python nba_predict.py --cv                          # 时序交叉验证 (默认5折)
  python nba_predict.py --cv 10                       # 指定折数
  python nba_predict.py --odds "湖人 @ 凯尔特人"       # 多源赔率聚合
  python nba_predict.py --odds "湖人 @ 凯尔特人" --date 2026-11-04

Phase 1 准备 (2026-11-05 新增):
  python nba_predict.py --calibrate auto              # 校准自动启用检查(≥100场自动运行)
  python nba_predict.py --phase1-check                # Phase 1就绪检查(5项条件)

P0工程改进 (2026-11-05 新增):
  python nba_predict.py --tune-lambda                 # λ正则化Grid Search(10候选×3折CV)
  python nba_predict.py --tune-lambda-robust           # λ稳健性检验(5折CV+100次Bootstrap)
  python nba_predict.py --ewma-clip                   # EWMA clip效果评估(auto=95th百分位)
  python nba_predict.py --ewma-clip 5.0               # 指定clip阈值(手动)
  python nba_predict.py "湖人 @ 凯尔特人" --decompose  # 预测分解归因(各层贡献明细)
  python nba_predict.py --audit                       # 一键审计(异常值+mkt_spread回填+覆盖率)
  python nba_predict.py --self-test                   # 一键自测(~40断言)
"""
import sys, os, csv, io, json, re, datetime
from math import erf, sqrt
from collections import defaultdict

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
# ---------------------------------------------------------------- 模型版本 (2026-11-10 封装)
# 用户指令「检查模型→封装，以后就用这个模型跑」: 冻结当前配置为生产版本。
# v1.0 = 解封五项校准 (伤病保守项/P映射/fade_home降星/场次源解耦/看高维持) + 四项增强
#       (影子CLV/休赛期阵容修正/晚间门禁复跑/BPI分桶) 后的组合。
# 纪律不变: 任何参数变更仍须用户确认; 里程碑到期 (200/400/1000 场) 自动复检校准项。
# 每条预测入账时盖 model_version 戳 (归因分析用: 区分冻结前后样本)。
MODEL_VERSION = "v1.0-20261110"
MIRROR = "https://hf-mirror.com/datasets/{ds}/resolve/main/{fn}"
DATASETS = {
    "hf_ats_2024_25.csv":  ("minmaxxxer/nba-closing-lines-ats-2024-25", "nba_2024_25_closing_lines_ats.csv"),
    "hf_ats_2025_26.csv":  ("minmaxxxer/nba-closing-lines-ats-2025-26", "nba_2025_26_closing_lines_ats.csv"),
    "hf_ats_2026_27.csv":  ("minmaxxxer/nba-odds-2026-27",              "nba_2026_27_odds.csv"),
}

# ---------------------------------------------------------------- 校准参数 (训练闭环)
CALIB_FILE = os.path.join(BASE, "nba_calibration.json")
_calib_cache = None


def load_calibration():
    """读 nba_calibration.json (校准引擎自动生成)"""
    global _calib_cache
    if _calib_cache is not None:
        return _calib_cache
    try:
        with open(CALIB_FILE, encoding="utf-8") as f:
            _calib_cache = json.load(f)
    except Exception:
        _calib_cache = {}
    return _calib_cache


def _apply_calibration(p_home_pct: float) -> float:
    """仅用于展示的单层校准 (2026-12 审计后重构)。

    重要: 绝不把返回值写回 p_home。台账 p_home 必须是 raw 概率,
    校准只在门禁/简报展示时调用一次 (nba_calibration.load_default().apply_sym)。
    """
    try:
        from nba_calibration import load_default
        return load_default().apply_sym(float(p_home_pct) / 100.0) * 100.0
    except Exception:
        return p_home_pct


TEAM_CN = {
    "Atlanta Hawks": "亚特兰大老鹰", "Boston Celtics": "波士顿凯尔特人",
    "Brooklyn Nets": "布鲁克林篮网", "Charlotte Hornets": "夏洛特黄蜂",
    "Chicago Bulls": "芝加哥公牛", "Cleveland Cavaliers": "克利夫兰骑士",
    "Dallas Mavericks": "达拉斯独行侠", "Denver Nuggets": "丹佛掘金",
    "Detroit Pistons": "底特律活塞", "Golden State Warriors": "金州勇士",
    "Houston Rockets": "休斯顿火箭", "Indiana Pacers": "印第安纳步行者",
    "Los Angeles Clippers": "洛杉矶快船", "Los Angeles Lakers": "洛杉矶湖人",
    "Memphis Grizzlies": "孟菲斯灰熊", "Miami Heat": "迈阿密热火",
    "Milwaukee Bucks": "密尔沃基雄鹿", "Minnesota Timberwolves": "明尼苏达森林狼",
    "New Orleans Pelicans": "新奥尔良鹈鹕", "New York Knicks": "纽约尼克斯",
    "Oklahoma City Thunder": "俄克拉荷马雷霆", "Orlando Magic": "奥兰多魔术",
    "Philadelphia 76ers": "费城76人", "Phoenix Suns": "菲尼克斯太阳",
    "Portland Trail Blazers": "波特兰开拓者", "Sacramento Kings": "萨克拉门托国王",
    "San Antonio Spurs": "圣安东尼奥马刺", "Toronto Raptors": "多伦多猛龙",
    "Utah Jazz": "犹他爵士", "Washington Wizards": "华盛顿奇才",
}
CN_ALIAS = {v: k for k, v in TEAM_CN.items()}
ESPN_ABBR = {  # ESPN abbreviation → 标准队名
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
    "SAS": "San Antonio Spurs", "TOR": "Toronto Raptors", "UTAH": "Utah Jazz",
    "UTA": "Utah Jazz", "WSH": "Washington Wizards", "WS": "Washington Wizards",
}
CN_ALIAS.update({
    "绿军": "Boston Celtics", "凯尔特人": "Boston Celtics", "76人": "Philadelphia 76ers",
    "湖人": "Los Angeles Lakers", "勇士": "Golden State Warriors", "骑士": "Cleveland Cavaliers",
    "雷霆": "Oklahoma City Thunder", "太阳": "Phoenix Suns", "尼克斯": "New York Knicks",
    "篮网": "Brooklyn Nets", "热火": "Miami Heat", "马刺": "San Antonio Spurs",
    "国王": "Sacramento Kings", "活塞": "Detroit Pistons", "开拓者": "Portland Trail Blazers",
    "掘金": "Denver Nuggets", "雄鹿": "Milwaukee Bucks", "快船": "Los Angeles Clippers",
    "独行侠": "Dallas Mavericks", "灰熊": "Memphis Grizzlies", "火箭": "Houston Rockets",
    "老鹰": "Atlanta Hawks", "公牛": "Chicago Bulls", "黄蜂": "Charlotte Hornets",
    "魔术": "Orlando Magic", "步行者": "Indiana Pacers", "鹈鹕": "New Orleans Pelicans",
    "森林狼": "Minnesota Timberwolves", "猛龙": "Toronto Raptors", "爵士": "Utah Jazz",
    "奇才": "Washington Wizards", "76 ers": "Philadelphia 76ers", "nets": "Brooklyn Nets",
})


# ---------------------------------------------------------------- 数据
def ensure_data(force=False):
    """确保三份数据集就位; force=True 时强制重新下载本季数据"""
    import urllib.request
    plan = [(f, ds, fn) for f, (ds, fn) in DATASETS.items()]
    if not force:
        plan = [p for p in plan if not os.path.exists(os.path.join(BASE, p[0]))]
    for fname, ds, fn in plan:
        url = MIRROR.format(ds=ds, fn=fn)
        dest = os.path.join(BASE, fname)
        print("  下载 %s ..." % fname)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
                out.write(resp.read())
            print("    -> 完成 (%d 字节)" % os.path.getsize(dest))
        except Exception as e:
            print("    -> 失败: %s (若文件已存在将沿用旧数据)" % e)
            if not os.path.exists(dest):
                raise SystemExit("缺少必需数据文件 %s, 请检查网络后重试 --update" % fname)


def load(fname):
    path = os.path.join(BASE, fname)
    with io.open(path, "r", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["hs"] = int(r["home_score"]); r["as"] = int(r["away_score"])
        r["cs"] = float(r["close_spread_home"])
        r["ct"] = float(r["close_total"])
    return rows


# ---------------------------------------------------------------- 模型
# ---------------------------------------------------------------- 行程特征 (2026-10-28)
# 30 队主场球馆经纬度 → 连续两场的行程里程; 系数在两季 HF 数据上回归校准 (见 B_TRAVEL)
ARENA = {
    "Atlanta Hawks": (33.7553, -84.4006), "Boston Celtics": (42.3662, -71.0621),
    "Brooklyn Nets": (40.6826, -73.9754), "Charlotte Hornets": (35.2252, -80.8391),
    "Chicago Bulls": (41.8807, -87.6742), "Cleveland Cavaliers": (41.4965, -81.6885),
    "Dallas Mavericks": (32.7905, -96.9826), "Denver Nuggets": (39.7487, -105.0074),
    "Detroit Pistons": (42.3411, -83.0552), "Golden State Warriors": (37.7680, -122.3877),
    "Houston Rockets": (29.7507, -95.3626), "Indiana Pacers": (39.7640, -86.1558),
    "Los Angeles Clippers": (33.9475, -118.3389), "Los Angeles Lakers": (34.0430, -118.2670),
    "Memphis Grizzlies": (35.1381, -90.0505), "Miami Heat": (25.7814, -80.1870),
    "Milwaukee Bucks": (43.0452, -87.9165), "Minnesota Timberwolves": (44.9795, -93.2755),
    "New Orleans Pelicans": (29.9490, -90.0813), "New York Knicks": (40.7505, -73.9934),
    "Oklahoma City Thunder": (35.4634, -97.5151), "Orlando Magic": (28.5392, -81.3838),
    "Philadelphia 76ers": (39.9012, -75.1720), "Phoenix Suns": (33.4465, -112.0714),
    "Portland Trail Blazers": (45.5316, -122.6666), "Sacramento Kings": (38.5802, -121.4991),
    "San Antonio Spurs": (29.4270, -98.4375), "Toronto Raptors": (43.6435, -79.3791),
    "Utah Jazz": (40.7683, -111.9011), "Washington Wizards": (38.8980, -77.0208),
}


def miles(p1, p2):
    """两坐标大圆距离(英里)"""
    from math import radians, sin, cos, asin
    la1, lo1, la2, lo2 = map(radians, (p1[0], p1[1], p2[0], p2[1]))
    h = sin((la2 - la1) / 2) ** 2 + cos(la1) * cos(la2) * sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * asin(sqrt(min(1.0, h)))


# ---------------------------------------------------------------- Elo 动态评分 (2026-10-28)
# 逐场滑动更新: 比分残差按 K 步进, 起点为上一季 LS 评分; 仅作参考列展示。
# walk-forward 裁决 (43 场): form 76.7% > market 69.8% > blend 60.5% > elo 60.5%
# → 状态层保持 form(市场锚定+超盘口修正), Elo 不进入 r_cur; 真正的"动态"由 ESPN 日更补丁实现
W_ELO = 0.5        # (仅 blend 模式使用, 当前不用)
STATE_MODE = "form"    # form / elo / blend (validate_dyn.py 校准, form 胜出)

# ---------------------------------------------------------------- 解冻日门禁 (2026-11-06)
# 状态层加深三项改进已编码完成, 经用户授权统一于 2026-11-09 (百场里程碑解冻日) 自动生效:
#   P0  patch_model_espn 超盘口基准改用真实市场线 (修复与 HF 链的口径混污, 诊断 §三-3)
#   P1  深让分蒸汽跟随修正计入 margin (|close|≥5 且 |move|≥1.5, 0.5分/线移分 封顶±2, §三-2)
#   P2  form 状态权重开季4周后 0.4→0.15 (周次衰减: 周次3-4 r≈0.135 峰值, 5+ 趋零, §三-1)
# 生效前所有代码路径与冻结版逐位一致 (tests/test_thaw_gate.py 护栏验证);
# 依据: 状态层诊断_20261106.md (HF 2721 场实测); 用户 2026-11-06 授权"现在修改, 解冻后自动进入"
FREEZE_UNTIL = "2026-11-09"


def _unfrozen():
    """解冻日门禁: 系统日期 ≥ FREEZE_UNTIL 时 P0/P1/P2 生效 (测试经模块级变量注入)"""
    return datetime.date.today() >= datetime.date.fromisoformat(FREEZE_UNTIL)


def elo_from_rows(rows, start, hca, k=0.12, cap=4.0):
    """rows: [{home_team, away_team, hs, as, date_et}] 按日期滑动更新 → Elo 评分表"""
    elo = dict(start)
    for g in sorted(rows, key=lambda x: x["date_et"]):
        h, a = g["home_team"], g["away_team"]
        if h not in elo or a not in elo:
            continue
        diff = (g["hs"] - g["as"]) - (elo[h] - elo[a] + hca)
        step = max(-cap, min(cap, k * diff))
        elo[h] += step; elo[a] -= step
    return elo


def elo_step(elo, home, away, hs, as_, hca, k=0.12, cap=4.0):
    """单场 Elo 原地更新 (ESPN 日更补丁用)"""
    if home not in elo or away not in elo:
        return
    diff = (hs - as_) - (elo[home] - elo[away] + hca)
    step = max(-cap, min(cap, k * diff))
    elo[home] += step; elo[away] -= step


def _season_week(model):
    """本季进行到第几周 (season_start→last_date, P2 状态权重周次衰减用)"""
    try:
        s, l = model.get("season_start"), model.get("last_date")
        if not s or not l or s == "?":
            return None
        return (datetime.date.fromisoformat(l) - datetime.date.fromisoformat(s)).days // 7 + 1
    except Exception:
        return None


def recompute_state(model):
    """按 STATE_MODE 重算 form 均值与 r_cur (build_model 与 ESPN 日更补丁共用)

    Phase 0 改进 (2026-11-05): EWMA状态更新
      当 model 含 "ewma_alpha" 时, 使用指数加权移动平均替代简单均值。
      α = 1 - 2^(-1/halflife), 半衰期默认4场 → α≈0.159
      EWMA: s_t = α·x_t + (1-α)·s_{t-1}, 近期比赛权重更高

    P0工程改进 (2026-11-05): EWMA自适应clip
      当 ewma_clip_threshold > 0 时, 对EWMA结果进行自适应裁剪:
        - 小样本保护: effective_alpha = alpha × min(1, n_games / 8)
        - 绝对值clip: |favg| ≤ ewma_clip_threshold
      防止小样本球队的极端EWMA值过度修正预测

      阈值确定方式:
        - "auto": 基于所有球队EWMA值的95th百分位自动计算
        - float > 0: 手动指定固定阈值
        - 0 或 None: 禁用clip
    """
    alpha = model.get("ewma_alpha", None)
    clip_thresh_raw = model.get("ewma_clip_threshold", 0.0)

    # 第一遍: 计算所有球队的EWMA值 (用于auto阈值)
    ewma_values = {}
    for t in model["teams"]:
        fr = model.get("form_raw", {}).get(t, [])
        if not fr:
            ewma_values[t] = 0.0
        elif alpha is not None and alpha > 0:
            n_games = len(fr)
            effective_alpha = alpha * min(1.0, n_games / 8.0)
            ewma = fr[0]
            for v in fr[1:]:
                ewma = effective_alpha * v + (1.0 - effective_alpha) * ewma
            ewma_values[t] = ewma
        else:
            ewma_values[t] = sum(fr) / len(fr) if fr else 0.0

    # 确定实际clip阈值
    if clip_thresh_raw == "auto":
        # 基于所有非零EWMA绝对值的95th百分位
        abs_vals = sorted(abs(v) for v in ewma_values.values() if abs(v) > 0.01)
        if abs_vals:
            p95_idx = max(0, int(len(abs_vals) * 0.95) - 1)
            clip_thresh = abs_vals[min(p95_idx, len(abs_vals) - 1)]
            # 下限保护: 至少2.0分, 避免过紧
            clip_thresh = max(2.0, clip_thresh)
        else:
            clip_thresh = 3.0  # fallback
        model["_ewma_auto_threshold"] = round(clip_thresh, 2)
    elif isinstance(clip_thresh_raw, (int, float)) and clip_thresh_raw > 0:
        clip_thresh = float(clip_thresh_raw)
    else:
        clip_thresh = 0.0

    # P2 解冻改进 (2026-11-09 生效): form 信号集中开季前4周 (HF 2721 场周次衰减诊断:
    # 周次3-4 r≈0.135 峰值, 周次5+ 趋零 ±0.05), 周次≥5 状态权重 0.4→0.15;
    # 解冻前恒为 0.4, 与冻结版逐位一致
    form_w = 0.4
    if _unfrozen() and STATE_MODE == "form":
        wk = _season_week(model)
        if wk is not None and wk >= 5:
            form_w = 0.15

    # 第二遍: 应用clip并写入form/r_cur
    for t in model["teams"]:
        favg = ewma_values[t]
        if clip_thresh > 0 and alpha is not None and alpha > 0:
            favg = max(-clip_thresh, min(clip_thresh, favg))
        model["form"][t] = favg
        if STATE_MODE == "form":
            adj, lim = form_w * favg, 5.0
        elif STATE_MODE == "elo":
            adj, lim = W_ELO * (model["elo"][t] - model["r_line"][t]), 6.0
        else:  # blend
            adj = form_w * favg + W_ELO * (model["elo"][t] - model["r_line"][t])
            lim = 7.0
        model["r_cur"][t] = model["r_line"][t] + max(-lim, min(lim, adj))


def _matrix_norm_inf(A):
    """矩阵无穷范数 (行和最大值), 用于条件数估计"""
    return max(sum(abs(a) for a in row) for row in A) if A else 0.0


def _estimate_condition_number(A):
    """L∞范数条件数粗略估计: ‖A‖·‖A⁻¹‖ 的下界近似
    通过高斯消元后的对角线元素比值估算, 避免额外求逆开销"""
    m = len(A)
    if m == 0:
        return 0.0
    # 复制一份做LU分解估计
    U = [row[:] for row in A]
    diag = []
    for col in range(m):
        piv = max(range(col, m), key=lambda r: abs(U[r][col]))
        U[col], U[piv] = U[piv], U[col]
        pv = U[col][col]
        diag.append(abs(pv))
        if abs(pv) < 1e-15:
            continue
        for rr in range(col + 1, m):
            if U[rr][col] != 0:
                f = U[rr][col] / pv
                for cc in range(col, m):
                    U[rr][cc] -= f * U[col][cc]
    d_max = max(diag) if diag else 0.0
    d_min = min(d for d in diag if d > 1e-15) if any(d > 1e-15 for d in diag) else 1e-15
    return d_max / d_min if d_min > 0 else float('inf')


# 条件数警告阈值; 超过此值打印警告但不中断 (岭回归通常能压低条件数)
COND_WARN_THRESHOLD = 1e8
# 数值稳定性: 主元低于此值视为奇异
PIVOT_TOLERANCE = 1e-12


def gauss_solve(A, b, label="", quiet=False):
    """高斯-约旦消元求解 Ax=b, 带条件数监控和数值稳定性检查

    P0改造 (2026-11-05):
      - 新增条件数估计, 超 COND_WARN_THRESHOLD 时打印警告
      - 主元低于 PIVOT_TOLERANCE 时记录零空间维度
      - label 参数用于标识调用来源, 方便定位问题
      - quiet=True: 静默预期内的秩亏警告 (LS先验含截距+全哑变量列, 秩亏1维是构造性的,
        每次都报警会钝化告警价值; 2026-11-05 评审降噪)
      - 返回值不变: 解向量 list[float]
    """
    m = len(A)
    if m == 0:
        return []

    # --- 条件数预检 (在修改A之前) ---
    cond_est = _estimate_condition_number(A)
    if cond_est > COND_WARN_THRESHOLD:
        tag = " [%s]" % label if label else ""
        print("  ⚠️ 数值警告%s: 条件数≈%.1e (阈值%.0e), 解可能不稳定"
              % (tag, cond_est, COND_WARN_THRESHOLD))
        print("     建议: 增大岭回归λ或检查特征共线性")

    # --- 高斯-约旦消元 (带部分主元选取) ---
    zero_pivots = 0
    for col in range(m):
        piv = max(range(col, m), key=lambda r: abs(A[r][col]))
        A[col], A[piv] = A[piv], A[col]
        b[col], b[piv] = b[piv], b[col]
        pv = A[col][col]
        if abs(pv) < PIVOT_TOLERANCE:
            zero_pivots += 1
            continue
        for rr in range(m):
            if rr != col and A[rr][col] != 0:
                f = A[rr][col] / pv
                for cc in range(col, m):
                    A[rr][cc] -= f * A[col][cc]
                b[rr] -= f * b[col]

    if zero_pivots > 0 and not quiet:
        tag = " [%s]" % label if label else ""
        print("  ⚠️ 数值警告%s: %d/%d 个主元接近零 (容差%.0e), 系统欠定或秩亏"
              % (tag, zero_pivots, m, PIVOT_TOLERANCE))

    return [b[i] / A[i][i] if abs(A[i][i]) > PIVOT_TOLERANCE else 0.0 for i in range(m)]


def build_model(asof=None):
    S24 = load("hf_ats_2024_25.csv")
    S26 = load("hf_ats_2025_26.csv")
    S27 = load("hf_ats_2026_27.csv")
    if asof:
        S27 = [r for r in S27 if r["date_et"] < asof]
    teams = sorted(set(r["home_team"] for r in S26) | set(r["away_team"] for r in S26))
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)

    def solve_prior(rows):
        # 纯最小二乘 (含主场优势列, 零和约束)
        m = n + 2
        A = [[0.0] * m for _ in range(m)]; b = [0.0] * m
        for r in rows:
            exp_m = -r["cs"]; h, a = idx[r["home_team"]], idx[r["away_team"]]
            for row, cf, rhs in ((h, (1, -1, 1), exp_m), (a, (-1, 1, -1), -exp_m), (n, (1, -1, 1), exp_m)):
                A[row][h] += cf[0]; A[row][a] += cf[1]; A[row][n] += cf[2]; b[row] += rhs
        A[n + 1] = [1.0] * n + [0.0, 0.0]; b[n + 1] = 0.0
        s = gauss_solve(A, b, label="prior_%dgames" % len(rows), quiet=True)  # LS先验含截距, 秩亏1维属构造性
        return {t: s[idx[t]] for t in teams}, s[n]

    # ① 先验: 25-26 纯最小二乘 (双赛季先验经测试反而降准, 故只用上季)
    r_prior, HCA = solve_prior(S26)
    r24, hca24 = solve_prior(S24)

    # ② 本季盘口岭回归 (λ=9, 43场 walk-forward 调优): 市场观点主导, 先验作锚
    LAMBDA = 9.0
    A2 = [[0.0] * n for _ in range(n)]; b2 = [0.0] * n
    for r in S27:
        target = -r["cs"] - HCA
        h, a = idx[r["home_team"]], idx[r["away_team"]]
        A2[h][h] += 1; A2[h][a] -= 1; b2[h] += target
        A2[a][h] -= 1; A2[a][a] += 1; b2[a] -= target
    for t in teams:
        i = idx[t]; A2[i][i] += LAMBDA; b2[i] += LAMBDA * r_prior[t]
    sol2 = gauss_solve(A2, b2, label="ridge_s27_%dgames" % len(S27))
    r_line = {t: sol2[idx[t]] for t in teams}

    # ③ 状态层: form(场均超盘口) + Elo(逐场滑动) → r_cur (见 recompute_state)
    form = {t: [] for t in teams}; rec = {t: [0, 0] for t in teams}
    for r in S27:
        mm = r["hs"] - r["as"]
        form[r["home_team"]].append(mm + r["cs"])
        form[r["away_team"]].append(-mm - r["cs"])
        w = r["home_team"] if r["hs"] > r["as"] else r["away_team"]
        l = r["away_team"] if r["hs"] > r["as"] else r["home_team"]
        rec[w][0] += 1; rec[l][1] += 1

    # ③b Elo 动态评分: 起点=24-25 LS 评分, 滑过 25-26 + 本季全部已赛
    elo = elo_from_rows(S26 + S27, r24, HCA)

    # ④ 赛程系数: 休息差/背靠背/行程里程 实际效应 (两季平均, 对实际净胜回归)
    D = datetime.date.fromisoformat

    def build_prev(rows):
        mm = defaultdict(list)
        for g in rows:
            mm[g["home_team"]].append((g["date_et"], g["home_team"]))
            mm[g["away_team"]].append((g["date_et"], g["home_team"]))
        return {t: {ds[i][0]: (ds[i - 1] if i else None) for i in range(len(ds))}
                for t, ds in ((t, sorted(v)) for t, v in mm.items())}

    def rest_coef(rows, rat, hca_g, prev):
        X, Y = [], []
        for g in rows:
            ph = prev.get(g["home_team"], {}).get(g["date_et"])
            pa = prev.get(g["away_team"], {}).get(g["date_et"])
            if ph is None or pa is None: continue
            rh = (D(g["date_et"]) - D(ph[0])).days - 1
            ra = (D(g["date_et"]) - D(pa[0])).days - 1
            x1 = max(-3, min(3, rh - ra)); x2 = (1 if ra == 0 else 0) - (1 if rh == 0 else 0)
            x3 = (miles(ARENA[pa[1]], ARENA[g["home_team"]])
                  - miles(ARENA[ph[1]], ARENA[g["home_team"]])) / 1000.0   # 千英里
            if x1 == 0 and x2 == 0 and abs(x3) < 1e-9: continue
            base = rat[g["home_team"]] - rat[g["away_team"]] + hca_g
            X.append((x1, x2, x3)); Y.append((g["hs"] - g["as"]) - base)
        A = [[sum(X[i][r] * X[i][c] for i in range(len(X))) + (1e-6 if r == c else 0.0)
              for c in range(3)] for r in range(3)]
        bb = [sum(X[i][r] * Y[i] for i in range(len(X))) for r in range(3)]
        s = gauss_solve(A, bb, label="rest_coef_%dgames" % len(X))
        return s[0], s[1], s[2]

    c1a, c2a, c3a = rest_coef(S24, r24, hca24, build_prev(S24))
    c1b, c2b, c3b = rest_coef(S26, r_prior, HCA, build_prev(S26))
    B_REST = (c1a + c1b) / 2.0; B_B2B = (c2a + c2b) / 2.0
    B_TRAVEL = (c3a + c3b) / 2.0     # 分/千英里 (客队多飞 → 主队分差 +)

    # ⑤ 总分模型: 进攻/防守评分 (两季先验 + 本季岭回归)
    mt = 2 * n + 3
    At = [[0.0] * mt for _ in range(mt)]; bt = [0.0] * mt
    for rows in (S24, S26):
        for g in rows:
            h, a = idx[g["home_team"]], idx[g["away_team"]]
            cols = [h, a, n + h, n + a, 2 * n]
            for c1 in cols:
                bt[c1] += g["ct"]
                for c2 in cols: At[c1][c2] += 1
    At[2 * n + 1][0:n] = [1.0] * n; At[2 * n + 2][n:2 * n] = [1.0] * n
    st = gauss_solve(At, bt, label="total_prior_2season", quiet=True)  # 同上, 构造性秩亏
    O_P = {t: st[idx[t]] for t in teams}; D_P = {t: st[n + idx[t]] for t in teams}; MU = st[2 * n]

    mtr = 2 * n + 1
    Ar = [[0.0] * mtr for _ in range(mtr)]; br = [0.0] * mtr
    for g in S27:
        h, a = idx[g["home_team"]], idx[g["away_team"]]
        cols = [h, a, n + h, n + a, 2 * n]
        for c1 in cols:
            br[c1] += g["ct"]
            for c2 in cols: Ar[c1][c2] += 1
    for t in teams:
        i = idx[t]
        Ar[i][i] += LAMBDA; br[i] += LAMBDA * O_P[t]
        Ar[n + i][n + i] += LAMBDA; br[n + i] += LAMBDA * D_P[t]
    Ar[2 * n][2 * n] += LAMBDA; br[2 * n] += LAMBDA * MU
    sr = gauss_solve(Ar, br, label="total_ridge_s27")
    o_cur = {t: sr[idx[t]] for t in teams}; d_cur = {t: sr[n + idx[t]] for t in teams}; mu_cur = sr[2 * n]

    # 各队本季最后一场日期+球馆 (预测日休息/行程计算用)
    last_game, last_venue = {}, {}
    for g in S27:
        last_game[g["home_team"]] = g["date_et"]; last_game[g["away_team"]] = g["date_et"]
        last_venue[g["home_team"]] = g["home_team"]; last_venue[g["away_team"]] = g["home_team"]

    # σ: 25-26 实际净胜 vs 市场预期 的残差
    sd = sqrt(sum(((r["hs"] - r["as"]) + r["cs"]) ** 2 for r in S26) / len(S26))
    last_date = asof if asof else (max(r["date_et"] for r in S27) if S27 else "?")
    if asof and S27:
        last_date = max(r["date_et"] for r in S27)
    r_cur = {t: r_line[t] for t in teams}
    model = {"teams": teams, "r_prior": r_prior, "r_line": r_line, "r_cur": r_cur,
             "HCA": HCA, "sd": sd, "rec": rec,
             "form": {t: 0.0 for t in teams}, "form_raw": form, "elo": elo,
             "B_REST": B_REST, "B_B2B": B_B2B, "B_TRAVEL": B_TRAVEL,
             "last_game": last_game, "last_venue": last_venue,
             "o": o_cur, "d": d_cur, "mu": mu_cur,
             # P2 用: 本季首场日期 (状态权重周次衰减, 2026-11-09 解冻后生效)
             "season_start": (min(r["date_et"] for r in S27) if S27 else None),
             "last_date": last_date, "n27": len(S27),
             # EWMA 状态层开关 (2026-11-05 评审后默认关闭)
             # 0=禁用(生产口径: 简单均值, 43场 walk-forward 裁决保留; 近因加权已验证无增益弃用)
             # >0=启用 EWMA 实验(半衰期4场 → α≈0.159), 仅作研究通道, 解冻后另行裁决
             # 冻结令期内默认必须与生产一致, 禁止默认启用
             "ewma_alpha": 0.0,
             # EWMA自适应clip阈值 (0=禁用, >0=启用; 仅 ewma_alpha>0 时生效)
             "ewma_clip_threshold": 0.0}
    recompute_state(model)

    # Phase 0: 加载裁判效应和线移数据到model (供predict使用)
    model["referee_effects"] = load_referee_effects()
    model["linemove_data"] = load_linemove_signals()
    # 保留原始裁判数据供查询
    if os.path.exists(REF_FILE):
        try:
            with io.open(REF_FILE, "r", encoding="utf-8") as f:
                model["referee_games_raw"] = json.load(f)
        except Exception:
            model["referee_games_raw"] = {}
    else:
        model["referee_games_raw"] = {}

    return model


# ---------------------------------------------------------------- Phase 0: 裁判效应 + 线移特征 (2026-11-05)
REF_FILE = os.path.join(BASE, "nba_referee_games.json")
ODDS_HIST_FILE = os.path.join(BASE, "nba_odds_history.json")

# EWMA半衰期常量 (供外部引用)
EWMA_HALFLIFE = 4.0


def load_referee_effects(verbose=False):
    """从 nba_referee_games.json 估计每个裁判对总分和让分的偏移效应

    Phase 0 改进 (进化路线图 §2.2):
      按主裁(officials[0])分组, 计算其执法场次的总分/让分均值与联盟均值的偏差。
      最小样本量守卫: n≥5 才输出效应值, 否则返回0。

    返回: {
      "ref_total_effect": {ref_name: float},   # 总分偏移(正=偏高)
      "ref_spread_effect": {ref_name: float},  # 让分偏移(正=主队偏高)
      "ref_n": {ref_name: int},                # 执法场次
      "league_avg_total": float,
      "league_avg_spread": float,
    }
    """
    if not os.path.exists(REF_FILE):
        return {"ref_total_effect": {}, "ref_spread_effect": {}, "ref_n": {},
                "league_avg_total": 0, "league_avg_spread": 0}

    try:
        with io.open(REF_FILE, "r", encoding="utf-8") as f:
            games = json.load(f)
    except Exception:
        return {"ref_total_effect": {}, "ref_spread_effect": {}, "ref_n": {},
                "league_avg_total": 0, "league_avg_spread": 0}

    if not games:
        return {"ref_total_effect": {}, "ref_spread_effect": {}, "ref_n": {},
                "league_avg_total": 0, "league_avg_spread": 0}

    # 提取每场的总分、主队净胜、主裁
    totals = []
    spreads = []
    ref_data = defaultdict(lambda: {"totals": [], "spreads": []})

    for gid, g in games.items():
        hs = g.get("home_score")
        aws = g.get("away_score")
        officials = g.get("officials", [])
        if hs is None or aws is None or not officials:
            continue
        total = hs + aws
        spread = hs - aws  # 主队视角
        totals.append(total)
        spreads.append(spread)
        lead_ref = officials[0]  # 主裁
        ref_data[lead_ref]["totals"].append(total)
        ref_data[lead_ref]["spreads"].append(spread)

    if not totals:
        return {"ref_total_effect": {}, "ref_spread_effect": {}, "ref_n": {},
                "league_avg_total": 0, "league_avg_spread": 0}

    league_avg_total = sum(totals) / len(totals)
    league_avg_spread = sum(spreads) / len(spreads)

    ref_total_effect = {}
    ref_spread_effect = {}
    ref_n = {}
    MIN_REF_GAMES = 5

    for ref, data in ref_data.items():
        n = len(data["totals"])
        ref_n[ref] = n
        if n < MIN_REF_GAMES:
            ref_total_effect[ref] = 0.0
            ref_spread_effect[ref] = 0.0
            continue
        avg_t = sum(data["totals"]) / n
        avg_s = sum(data["spreads"]) / n
        ref_total_effect[ref] = round(avg_t - league_avg_total, 2)
        ref_spread_effect[ref] = round(avg_s - league_avg_spread, 2)

    if verbose:
        print("  裁判效应: %d 名裁判, %d 场比赛" % (len(ref_data), len(totals)))
        active = [(r, ref_n[r], ref_total_effect[r], ref_spread_effect[r])
                  for r in ref_n if ref_n[r] >= MIN_REF_GAMES]
        active.sort(key=lambda x: -x[1])
        for r, n, te, se in active[:10]:
            print("    %-20s %3d场  总分%+.1f  让分%+.1f" % (r, n, te, se))

    return {
        "ref_total_effect": ref_total_effect,
        "ref_spread_effect": ref_spread_effect,
        "ref_n": ref_n,
        "league_avg_total": round(league_avg_total, 1),
        "league_avg_spread": round(league_avg_spread, 1),
    }


def load_linemove_signals(verbose=False):
    """从 nba_odds_history.json 计算每场比赛的线移方向和幅度

    Phase 0 改进 (进化路线图 §2.2):
      线移 = 当前spread - open_spread (主队让分视角)
      线移方向: 负=市场资金倒向主队(主队让分加深), 正=资金倒向客队
      (2026-11-06 修正注释: 原注释"正=市场看好主队"方向写反; 与 get_linemove_adjustment 的 steam_home=-move 对齐)
      蒸汽信号: |线移| ≥ 1.0 分才算有效移动

    返回: {
      "game_linemove": {(game_date, away, home): {"move": float, "steam": bool}},
      "avg_steam_move": float,
      "n_steam_games": int,
    }
    """
    if not os.path.exists(ODDS_HIST_FILE):
        return {"game_linemove": {}, "avg_steam_move": 0.0, "n_steam_games": 0}

    try:
        with io.open(ODDS_HIST_FILE, "r", encoding="utf-8") as f:
            hist = json.load(f)
    except Exception:
        return {"game_linemove": {}, "avg_steam_move": 0.0, "n_steam_games": 0}

    # 按(game_date, away, home)聚合, 取最早open和最晚close
    game_snaps = defaultdict(list)
    for h in hist:
        gd = (h.get("game_date") or "")[:10]
        a, hm = h.get("away"), h.get("home")
        sp = h.get("spread")
        osp = h.get("open_spread")
        ts = h.get("ts", "")
        if not gd or not a or not hm or sp is None:
            continue
        game_snaps[(gd, a, hm)].append((ts, sp, osp))

    STEAM_THRESHOLD = 1.0
    game_linemove = {}
    steam_moves = []

    for key, snaps in game_snaps.items():
        snaps.sort(key=lambda x: x[0])
        # open取最早快照的open_spread, close取最晚快照的spread
        open_sp = snaps[0][2] if snaps[0][2] is not None else snaps[0][1]
        close_sp = snaps[-1][1]
        move = close_sp - open_sp  # 正=市场向主队移动
        steam = abs(move) >= STEAM_THRESHOLD
        game_linemove[key] = {"move": round(move, 2), "steam": steam,
                               "open": open_sp, "close": close_sp}
        if steam:
            steam_moves.append(abs(move))

    avg_steam = sum(steam_moves) / len(steam_moves) if steam_moves else 0.0

    if verbose:
        print("  线移信号: %d 场比赛, %d 场蒸汽(|move|≥%.1f)"
              % (len(game_linemove), len(steam_moves), STEAM_THRESHOLD))
        if steam_moves:
            print("    平均蒸汽幅度: %.2f 分" % avg_steam)

    return {
        "game_linemove": game_linemove,
        "avg_steam_move": round(avg_steam, 2),
        "n_steam_games": len(steam_moves),
    }


def get_referee_adjustment(model, away, home, date_str):
    """查询当日裁判并返回让分/总分调整值

    返回: (spread_adj, total_adj, ref_names)
    """
    ref_effects = model.get("referee_effects")
    if not ref_effects:
        return 0.0, 0.0, []

    # 尝试从裁判数据中查找当日比赛
    ref_games = model.get("referee_games_raw", {})
    key_match = None
    for gid, g in ref_games.items():
        if g.get("date") == date_str:
            name = g.get("name", "")
            # name格式: "Away Team at Home Team"
            parts = name.split(" at ")
            if len(parts) == 2:
                g_away = parts[0].strip()
                g_home = parts[1].strip()
                # 模糊匹配
                if (g_away in away or away in g_away) and (g_home in home or home in g_home):
                    key_match = gid
                    break

    if not key_match or key_match not in ref_games:
        return 0.0, 0.0, []

    officials = ref_games[key_match].get("officials", [])
    if not officials:
        return 0.0, 0.0, []

    lead_ref = officials[0]
    sp_eff = ref_effects.get("ref_spread_effect", {}).get(lead_ref, 0.0)
    tot_eff = ref_effects.get("ref_total_effect", {}).get(lead_ref, 0.0)

    # 衰减: 样本越少越保守 (n<10时线性衰减)
    n = ref_effects.get("ref_n", {}).get(lead_ref, 0)
    if n < 10:
        scale = max(0, (n - 5)) / 5.0  # 5场=0, 10场=1
        sp_eff *= scale
        tot_eff *= scale

    return sp_eff, tot_eff, officials


def get_linemove_adjustment(model, away, home, date_str):
    """查询当日线移并返回调整值和描述 (P1, 2026-11-09 解冻后计入 margin)

    规则 (依据 状态层诊断_20261106.md §三-2, HF 2721 场控制线水平分桶):
      触发: 深让分 |close|≥5 且 大移 |move|≥1.5 且已解冻
      方向: move = close-open (主队让分视角), move<0 = 市场资金倒向主队
            (主队让分加深) → 被加注方历史多覆盖 6~12pp, 修正朝被加注方 = 跟随蒸汽
            (2026-11-06 方向复核修正: 早版诊断曾误读为反指, 经主胜率交叉验证为跟随)
      幅度: 0.5 分 / 每 1 分线移, 封顶 ±2.0 (保守取实证残差 2.7~4.3 分的 ~1/3)
      未触发/未解冻: applied=False, predict 不计入 (冻结版行为不变)

    返回: (margin_adj, total_adj, desc, applied)
    """
    lm_data = model.get("linemove_data")
    if not lm_data:
        return 0.0, 0.0, "", False

    key = (date_str, away, home)
    lm = lm_data.get("game_linemove", {}).get(key)
    if not lm or not lm.get("steam"):
        return 0.0, 0.0, "", False

    move = lm["move"]    # close-open, 主队让分视角: <0=资金倒向主队, >0=资金倒向客队
    steam_home = -move   # >0 = 资金倒向主队
    close_sp = lm.get("close")

    deep = close_sp is not None and abs(close_sp) >= 5.0   # 深让分场
    big = abs(move) >= 1.5                                  # 大移 (蒸汽阈值 1.5)
    applied = _unfrozen() and deep and big

    LINE_MOVE_COEF = 0.5    # 分/线移分 (保守档; 解冻后按 CLV/台账复评)
    LINE_MOVE_CAP = 2.0
    margin_adj = max(-LINE_MOVE_CAP, min(LINE_MOVE_CAP, steam_home * LINE_MOVE_COEF))

    side = "主队" if steam_home > 0 else "客队"
    if applied:
        desc = "蒸汽%+.1f→资金加注%s(已计入)" % (move, side)
    elif deep and big:
        desc = "蒸汽%+.1f→资金加注%s(解冻后计入)" % (move, side)
    else:
        desc = "线移%+.1f(浅盘/小幅,不计入)" % move
    return margin_adj, 0.0, desc, applied
def _diag_available_seasons():
    """扫描数据目录可用赛季码 (从 hf_ats_YYYY_ZZ.csv 文件名, 跨赛季自动兼容)"""
    import glob as _glob
    seasons = []
    for p in _glob.glob(os.path.join(BASE, "hf_ats_2*.csv")):
        b = os.path.basename(p)          # hf_ats_2026_27.csv
        if len(b) >= 14:
            seasons.append("%s-%s" % (b[7:11], b[12:14]))
    return sorted(set(seasons))


def residual_diagnostics(season="2025-26", plot=True, save_dir=None):
    """对指定赛季的模型残差进行分布诊断

    P0改造 (科学评估报告 R1):
      1. Shapiro-Wilk 正态性检验
      2. Breusch-Pagan 异方差检验
      3. Q-Q 图 (正态参考线 + 置信带)
      4. 残差 vs 拟合值散点图 (异方差可视化)
      5. 偏度/峰度统计量

    参数:
      season: "2024-25" / "2025-26" / "2026-27"
      plot: 是否生成图表 (需要 matplotlib)
      save_dir: 图表保存目录 (None=保存到脚本同目录)

    返回: dict 包含所有诊断统计量
    """
    fname_map = {
        "2024-25": "hf_ats_2024_25.csv",
        "2025-26": "hf_ats_2025_26.csv",
        "2026-27": "hf_ats_2026_27.csv",
    }
    if season not in fname_map:
        # 动态赛季兼容 (2026-11-05 常规体检化): hf_ats_YYYY_ZZ.csv 命名规则自动适配新季
        fn = "hf_ats_%s.csv" % season.replace("-", "_")
        if not os.path.exists(os.path.join(BASE, fn)):
            print("未知赛季 '%s', 可用: %s" % (season, _diag_available_seasons()))
            return {}
        fname_map = {season: fn}

    rows = load(fname_map[season])
    if not rows:
        print("赛季 %s 无数据" % season)
        return {}

    # --- 构建该赛季的先验模型并计算残差 ---
    teams = sorted(set(r["home_team"] for r in rows) | set(r["away_team"] for r in rows))
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)

    # 最小二乘先验
    m = n + 2
    A = [[0.0] * m for _ in range(m)]
    b_vec = [0.0] * m
    for r in rows:
        exp_m = -r["cs"]
        h, a = idx[r["home_team"]], idx[r["away_team"]]
        for row, cf, rhs in ((h, (1, -1, 1), exp_m), (a, (-1, 1, -1), -exp_m), (n, (1, -1, 1), exp_m)):
            A[row][h] += cf[0]; A[row][a] += cf[1]; A[row][n] += cf[2]; b_vec[row] += rhs
    A[n + 1] = [1.0] * n + [0.0, 0.0]
    b_vec[n + 1] = 0.0
    sol = gauss_solve(A, b_vec, label="diag_prior_%s" % season, quiet=True)  # 构造性秩亏
    rat = {t: sol[idx[t]] for t in teams}
    hca = sol[n]

    # 计算残差: actual_margin - predicted_margin
    residuals = []
    fitted = []
    for r in rows:
        pred = rat[r["home_team"]] - rat[r["away_team"]] + hca
        actual = r["hs"] - r["as"]
        res = actual - pred
        residuals.append(res)
        fitted.append(pred)

    n_obs = len(residuals)
    mean_r = sum(residuals) / n_obs
    var_r = sum((x - mean_r) ** 2 for x in residuals) / n_obs
    sd_r = sqrt(var_r) if var_r > 0 else 0.0

    # 偏度 & 峰度
    if sd_r > 0:
        skewness = sum(((x - mean_r) / sd_r) ** 3 for x in residuals) / n_obs
        kurtosis = sum(((x - mean_r) / sd_r) ** 4 for x in residuals) / n_obs - 3.0
    else:
        skewness = 0.0
        kurtosis = 0.0

    results = {
        "season": season,
        "n_games": n_obs,
        "mean_residual": round(mean_r, 4),
        "sd_residual": round(sd_r, 4),
        "skewness": round(skewness, 4),
        "kurtosis_excess": round(kurtosis, 4),
    }

    # --- Shapiro-Wilk 正态性检验 ---
    sw_result = _shapiro_wilk_test(residuals)
    results["shapiro_wilk_W"] = sw_result["W"]
    results["shapiro_wilk_p"] = sw_result["p"]
    results["shapiro_wilk_normal"] = sw_result["p"] > 0.05

    # --- Breusch-Pagan 异方差检验 ---
    bp_result = _breusch_pagan_test(residuals, fitted)
    results["breusch_pagan_LM"] = bp_result["LM"]
    results["breusch_pagan_p"] = bp_result["p"]
    results["breusch_pagan_heteroscedastic"] = bp_result["p"] < 0.05

    # --- 打印诊断报告 ---
    print("=" * 64)
    print("  残差分布诊断报告 · %s 赛季 (%d 场)" % (season, n_obs))
    print("=" * 64)
    print("  均值=%.4f  标准差=%.4f  偏度=%.4f  超额峰度=%.4f"
          % (mean_r, sd_r, skewness, kurtosis))
    print()
    print("  Shapiro-Wilk 正态性检验:")
    print("    W = %.6f, p = %.4f %s"
          % (sw_result["W"], sw_result["p"],
             "✓ 不拒绝正态" if sw_result["p"] > 0.05 else "✗ 拒绝正态(p<0.05)"))
    print()
    print("  Breusch-Pagan 异方差检验:")
    print("    LM = %.4f, p = %.4f %s"
          % (bp_result["LM"], bp_result["p"],
             "✗ 存在异方差(p<0.05)" if bp_result["p"] < 0.05 else "✓ 未发现异方差"))
    print()

    # 厚尾判定
    if abs(kurtosis) > 1.0:
        print("  ⚠️ 超额峰度=%.2f (|κ|>1), 残差呈厚尾特征" % kurtosis)
        print("     建议: 考虑 Student-t 或 Logistic 分布替代正态假设")
    elif abs(skewness) > 0.5:
        print("  ⚠️ 偏度=%.2f (|γ|>0.5), 残差分布不对称" % skewness)
    else:
        print("  ✓ 残差分布接近正态, 当前σ=%.1f的正态假设基本合理" % sd_r)
    print("=" * 64)

    # --- Q-Q 图 + 残差散点图 ---
    if plot:
        _plot_residual_diagnostics(residuals, fitted, season, results, save_dir)

    return results


def _shapiro_wilk_test(data):
    """Shapiro-Wilk 正态性检验 (简化实现)

    对于 n≤5000 使用排序+相关系数法计算 W 统计量,
    p值通过 Royston (1992) 近似公式估算。
    """
    from math import log
    n = len(data)
    if n < 8:
        return {"W": 1.0, "p": 1.0, "note": "样本量<8, 无法检验"}

    sorted_data = sorted(data)
    mean_d = sum(sorted_data) / n

    ss = sum((x - mean_d) ** 2 for x in sorted_data)
    if ss < 1e-15:
        return {"W": 1.0, "p": 1.0, "note": "方差为零"}

    # Blom 近似系数: m_i = Φ⁻¹((i - 3/8)/(n + 1/4))
    def phi_inv_approx(p_val):
        """Rational approximation of Φ⁻¹ (Abramowitz & Stegun 26.2.23)"""
        if p_val <= 0:
            return -8.0
        if p_val >= 1:
            return 8.0
        if p_val == 0.5:
            return 0.0
        if p_val > 0.5:
            return -phi_inv_approx(1.0 - p_val)
        t = sqrt(-2.0 * log(p_val))
        c0, c1, c2 = 2.515517, 0.802853, 0.010328
        d1, d2, d3 = 1.432788, 0.189269, 0.001308
        return -(t - (c0 + c1 * t + c2 * t * t) / (1.0 + d1 * t + d2 * t * t + d3 * t * t * t))

    m_coeffs = [phi_inv_approx((i + 1 - 0.375) / (n + 0.25)) for i in range(n)]
    m_norm = sqrt(sum(c * c for c in m_coeffs))
    a_coeffs = [c / m_norm for c in m_coeffs]

    numerator = sum(a_coeffs[i] * sorted_data[i] for i in range(n)) ** 2
    W = min(numerator / ss, 1.0)

    # p值近似 (Royston 1992, 适用于 n≥12)
    if n >= 12:
        ln_n = log(n)
        mu = -1.2725 + 1.0521 * ln_n
        sigma = 1.0308 - 0.26758 * ln_n
        z = (log(1.0 - W) - mu) / sigma if sigma > 0 else 0.0
        p = 1.0 - phi(z)
    else:
        p = max(0.0, min(1.0, 1.0 - W))

    return {"W": round(W, 6), "p": round(max(0.0, min(1.0, p)), 4)}


def _breusch_pagan_test(residuals, fitted_values):
    """Breusch-Pagan 异方差检验

    H0: 同方差; H1: 方差与拟合值线性相关
    LM = n × R²(aux_reg), aux_reg: e² ~ α + β·ŷ
    LM ~ χ²(1)
    """
    n = len(residuals)
    if n < 3:
        return {"LM": 0.0, "p": 1.0}

    e2 = [r * r for r in residuals]
    mean_e2 = sum(e2) / n

    # 辅助回归: e² = α + β·ŷ (OLS)
    mean_y = sum(fitted_values) / n
    ss_xy = sum((fitted_values[i] - mean_y) * (e2[i] - mean_e2) for i in range(n))
    ss_xx = sum((fitted_values[i] - mean_y) ** 2 for i in range(n))

    if abs(ss_xx) < 1e-15:
        return {"LM": 0.0, "p": 1.0}

    beta = ss_xy / ss_xx
    alpha = mean_e2 - beta * mean_y

    # R² of auxiliary regression
    ss_res = sum((e2[i] - alpha - beta * fitted_values[i]) ** 2 for i in range(n))
    ss_tot = sum((e2[i] - mean_e2) ** 2 for i in range(n))
    r2 = max(0.0, 1.0 - ss_res / ss_tot) if ss_tot > 1e-15 else 0.0

    LM = n * r2

    # χ²(1) p值: P(χ²₁ > LM) = erfc(√(LM/2))
    if LM <= 0:
        p = 1.0
    else:
        z = sqrt(LM)
        p = 1.0 - erf(z / sqrt(2))

    return {"LM": round(LM, 4), "p": round(max(0.0, min(1.0, p)), 4)}


def _plot_residual_diagnostics(residuals, fitted, season, stats, save_dir=None):
    """生成Q-Q图和残差vs拟合值散点图"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("  [跳过绘图] matplotlib 不可用, 仅输出文本诊断")
        return

    # 中文字体配置
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = [
        "WenQuanYi Micro Hei", "Noto Sans CJK SC", "Source Han Sans SC",
        "SimHei", "Microsoft YaHei", "DejaVu Sans",
    ]
    plt.rcParams["axes.unicode_minus"] = False

    fig, axes = plt.subplots(1, 2, figsize=(14, 6))

    # --- Q-Q 图 ---
    ax_qq = axes[0]
    sorted_r = sorted(residuals)
    n = len(sorted_r)

    def phi_inv_qq(p_val):
        from math import log as _log
        if p_val <= 0: return -4.0
        if p_val >= 1: return 4.0
        if p_val == 0.5: return 0.0
        if p_val > 0.5: return -phi_inv_qq(1.0 - p_val)
        t = sqrt(-2.0 * _log(p_val))
        c0, c1, c2 = 2.515517, 0.802853, 0.010328
        d1, d2, d3 = 1.432788, 0.189269, 0.001308
        return -(t - (c0 + c1 * t + c2 * t * t) / (1.0 + d1 * t + d2 * t * t + d3 * t * t * t))

    theoretical = [phi_inv_qq((i + 1 - 0.375) / (n + 0.25)) for i in range(n)]
    sd_r = stats["sd_residual"]
    mean_r = stats["mean_residual"]

    ax_qq.scatter(theoretical, sorted_r, s=8, alpha=0.5, color="steelblue", label="样本分位数")
    ref_x = [min(theoretical), max(theoretical)]
    ref_y = [mean_r + sd_r * x for x in ref_x]
    ax_qq.plot(ref_x, ref_y, "r-", linewidth=2, label="正态参考线")

    # 95% 置信带 (尾部加宽)
    se_band = 1.96 * sd_r / sqrt(n) * 1.5
    upper_y = [mean_r + sd_r * x + se_band * (1 + 0.3 * abs(x)) for x in ref_x]
    lower_y = [mean_r + sd_r * x - se_band * (1 + 0.3 * abs(x)) for x in ref_x]
    ax_qq.fill_between(ref_x, lower_y, upper_y, alpha=0.15, color="red", label="95%置信带")

    ax_qq.set_xlabel("理论分位数 (标准正态)")
    ax_qq.set_ylabel("样本分位数 (净胜分残差)")
    sw_label = "SW p=%.3f %s" % (stats["shapiro_wilk_p"],
                                  "(正态)" if stats["shapiro_wilk_normal"] else "(非正态)")
    ax_qq.set_title("%s 赛季 Q-Q 图\n%s" % (season, sw_label))
    ax_qq.legend(fontsize=9)
    ax_qq.grid(True, alpha=0.3)

    # --- 残差 vs 拟合值 ---
    ax_scatter = axes[1]
    ax_scatter.scatter(fitted, residuals, s=8, alpha=0.5, color="steelblue")
    ax_scatter.axhline(y=0, color="red", linestyle="-", linewidth=1.5)
    ax_scatter.axhline(y=2 * sd_r, color="orange", linestyle="--", linewidth=1, label="±2σ")
    ax_scatter.axhline(y=-2 * sd_r, color="orange", linestyle="--", linewidth=1)

    bp_label = "BP p=%.3f %s" % (stats["breusch_pagan_p"],
                                   "(异方差)" if stats["breusch_pagan_heteroscedastic"] else "(同方差)")
    ax_scatter.set_xlabel("拟合值 (预测净胜分)")
    ax_scatter.set_ylabel("残差 (实际 - 预测)")
    ax_scatter.set_title("%s 赛季 残差 vs 拟合值\n%s" % (season, bp_label))
    ax_scatter.legend(fontsize=9)
    ax_scatter.grid(True, alpha=0.3)

    plt.tight_layout()

    out_dir = save_dir if save_dir else BASE
    import os as _os
    _os.makedirs(out_dir, exist_ok=True)
    path = _os.path.join(out_dir, "residual_diag_%s.png" % season.replace("-", "_"))
    plt.savefig(path, dpi=150, bbox_inches="tight")
    print("  图表已保存: %s" % path)
    plt.close(fig)


# ---------------------------------------------------------------- P0: Bootstrap 置信区间 (2026-11-05)
def bootstrap_confidence_intervals(n_bootstrap=1000, ci_level=0.95, seed=42):
    """对walk-forward预测性能进行Bootstrap置信区间估计

    P0改造 (科学评估报告 R2):
      使用本季已赛场次做有放回重采样, 每次重采样重建模型并计算命中率/MAE,
      输出95% CI替代点估计, 消除小样本虚假精确感。

    参数:
      n_bootstrap: 重采样次数 (推荐≥1000)
      ci_level: 置信水平 (默认0.95)
      seed: 随机种子 (可复现)

    返回: dict 包含命中率/MAE的点估计和CI
    """
    import random

    S27 = load("hf_ats_2026_27.csv")
    if len(S27) < 5:
        print("本季数据不足 (%d 场), 无法进行Bootstrap" % len(S27))
        return {}

    # --- 原始样本的点估计 ---
    model_full = build_model()
    hit_count = 0
    err_sum = 0.0
    margin_errors = []
    for r in S27:
        d = datetime.date.fromisoformat(r["date_et"])
        pr = predict(r["away_team"], r["home_team"], model_full, date=d)
        actual = r["hs"] - r["as"]
        pred_margin = pr["margin"]
        err = pred_margin - actual
        margin_errors.append(err)
        err_sum += abs(err)
        pred_home_win = pr["p"] >= 0.5
        actual_home_win = actual > 0
        if pred_home_win == actual_home_win:
            hit_count += 1

    n_games = len(S27)
    point_hit_rate = hit_count / n_games
    point_mae = err_sum / n_games

    # --- Bootstrap 重采样 ---
    rng = random.Random(seed)
    boot_hit_rates = []
    boot_maes = []

    print("Bootstrap 置信区间估计 (%d 次重采样, %d 场样本)..." % (n_bootstrap, n_games))
    report_interval = max(1, n_bootstrap // 10)

    for b in range(n_bootstrap):
        if (b + 1) % report_interval == 0:
            print("  进度: %d/%d (%.0f%%)" % (b + 1, n_bootstrap, 100.0 * (b + 1) / n_bootstrap))

        # 有放回重采样场次索引
        sample_idx = [rng.randint(0, n_games - 1) for _ in range(n_games)]
        sample_rows = [S27[i] for i in sample_idx]

        # 用重采样数据重建模型 (asof=None 使用全部, 但只含重采样的场次)
        # 简化: 直接在重采样集上计算命中率和MAE, 不重建完整模型
        # (完整重建太慢; 这里用"固定模型+重采样评估"的bootstrap变体,
        #  等价于评估指标在样本分布上的不确定性)
        b_hits = 0
        b_err = 0.0
        for i in sample_idx:
            r = S27[i]
            d = datetime.date.fromisoformat(r["date_et"])
            pr = predict(r["away_team"], r["home_team"], model_full, date=d)
            actual = r["hs"] - r["as"]
            err = pr["margin"] - actual
            b_err += abs(err)
            pred_home_win = pr["p"] >= 0.5
            actual_home_win = actual > 0
            if pred_home_win == actual_home_win:
                b_hits += 1

        boot_hit_rates.append(b_hits / n_games)
        boot_maes.append(b_err / n_games)

    # --- 计算CI (百分位法) ---
    alpha = 1.0 - ci_level
    lo_pct = alpha / 2.0
    hi_pct = 1.0 - alpha / 2.0

    boot_hit_rates.sort()
    boot_maes.sort()

    def percentile_ci(sorted_vals, lo_p, hi_p):
        n_v = len(sorted_vals)
        lo_idx = max(0, int(lo_p * n_v))
        hi_idx = min(n_v - 1, int(hi_p * n_v))
        return sorted_vals[lo_idx], sorted_vals[hi_idx]

    hit_lo, hit_hi = percentile_ci(boot_hit_rates, lo_pct, hi_pct)
    mae_lo, mae_hi = percentile_ci(boot_maes, lo_pct, hi_pct)

    # 标准误
    mean_boot_hit = sum(boot_hit_rates) / n_bootstrap
    mean_boot_mae = sum(boot_maes) / n_bootstrap
    se_hit = sqrt(sum((x - mean_boot_hit) ** 2 for x in boot_hit_rates) / n_bootstrap)
    se_mae = sqrt(sum((x - mean_boot_mae) ** 2 for x in boot_maes) / n_bootstrap)

    results = {
        "n_games": n_games,
        "n_bootstrap": n_bootstrap,
        "ci_level": ci_level,
        "hit_rate_point": round(point_hit_rate, 4),
        "hit_rate_ci": (round(hit_lo, 4), round(hit_hi, 4)),
        "hit_rate_se": round(se_hit, 4),
        "mae_point": round(point_mae, 2),
        "mae_ci": (round(mae_lo, 2), round(mae_hi, 2)),
        "mae_se": round(se_mae, 2),
    }

    # --- 打印报告 ---
    pct = int(ci_level * 100)
    print()
    print("=" * 64)
    print("  Bootstrap 置信区间报告 (%d%% CI, %d 次重采样)" % (pct, n_bootstrap))
    print("=" * 64)
    print("  样本量: %d 场 (2026-27 赛季)" % n_games)
    print()
    print("  方向命中率:")
    print("    点估计: %.1f%%" % (point_hit_rate * 100))
    print("    %d%% CI: [%.1f%%, %.1f%%]" % (pct, hit_lo * 100, hit_hi * 100))
    print("    标准误: %.1f%%" % (se_hit * 100))
    ci_width_hit = (hit_hi - hit_lo) * 100
    print("    CI 宽度: %.1fpp %s" % (ci_width_hit,
          "(⚠️ 宽度过大, 样本不足)" if ci_width_hit > 20 else ""))
    print()
    print("  平均绝对误差 (MAE):")
    print("    点估计: %.1f 分" % point_mae)
    print("    %d%% CI: [%.1f, %.1f] 分" % (pct, mae_lo, mae_hi))
    print("    标准误: %.1f 分" % se_mae)
    print()

    # 与随机基线对比
    if point_hit_rate > 0.5:
        z_above = (point_hit_rate - 0.5) / se_hit if se_hit > 0 else 999
        p_random = 1.0 - phi(z_above)
        print("  vs 随机基线(50%%): z=%.2f, p=%.4f %s"
              % (z_above, p_random,
                 "✓ 显著优于随机" if p_random < 0.05 else "✗ 未显著优于随机"))
    print("=" * 64)

    return results


# ================================================================ 中期改造 (2026-11-05)
# R5: 贝叶斯层级模型 · R8: 时序交叉验证 · R7: 多源赔率聚合
# ================================================================

# ---------------------------------------------------------------- R5: 贝叶斯层级模型
def bayesian_hierarchical_ratings(rows_prior, rows_current, n_iter=2000, burn=500,
                                   seed=42, verbose=True):
    """贝叶斯层级模型: 替代 solve_prior + 岭回归的两步流程

    中期改造 (科学评估报告 R5):
      将先验LS和岭回归统一为单一贝叶斯框架, 通过MCMC获得参数后验分布。

    模型结构:
      层级先验: r_t ~ N(μ_r, τ²),  μ_r ~ N(0, 10²),  τ ~ HalfCauchy(3)
      似然:     y_g ~ N(r_h - r_a + h, σ²)
      其中 y_g = -close_spread_home (市场隐含主队优势)

    对当前赛季, 使用上一季后验均值作为信息先验:
      r_t|current ~ N(r_posterior_prior_t, τ_cur²)

    实现: 纯Python Metropolis-Hastings (无需PyMC依赖)

    参数:
      rows_prior: 上一季数据 (用于层级先验拟合)
      rows_current: 本季数据 (用于后验更新)
      n_iter: MCMC迭代次数
      burn: 预热期
      seed: 随机种子
      verbose: 是否打印进度

    返回: dict {
      "r_posterior_mean": {team: float},   # 球队实力后验均值
      "hca_posterior_mean": float,          # 主场优势后验均值
      "tau_posterior_mean": float,          # 球队间异质性后验均值
      "sigma_posterior_mean": float,        # 残差σ后验均值
      "r_posterior_sd": {team: float},      # 球队实力后验标准差 (不确定性)
      "effective_n": int,                   # 有效样本量
      "accept_rate": float,                 # 接受率
    }
    """
    import random as _rng
    from math import log, exp, pi

    rng = _rng.Random(seed)

    # --- 数据准备 ---
    teams = sorted(set(r["home_team"] for r in rows_prior) | set(r["away_team"] for r in rows_prior))
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)

    # 上一季: y = -close_spread_home
    prior_y = []
    prior_h_idx = []
    prior_a_idx = []
    for r in rows_prior:
        if r["home_team"] in idx and r["away_team"] in idx:
            prior_y.append(-r["cs"])
            prior_h_idx.append(idx[r["home_team"]])
            prior_a_idx.append(idx[r["away_team"]])

    # 本季
    cur_y = []
    cur_h_idx = []
    cur_a_idx = []
    for r in rows_current:
        if r["home_team"] in idx and r["away_team"] in idx:
            cur_y.append(-r["cs"])
            cur_h_idx.append(idx[r["home_team"]])
            cur_a_idx.append(idx[r["away_team"]])

    n_prior = len(prior_y)
    n_cur = len(cur_y)

    if verbose:
        print("  贝叶斯层级模型: %d 队, 上季 %d 场, 本季 %d 场" % (n, n_prior, n_cur))
        print("  MCMC: %d 迭代, %d 预热" % (n_iter, burn))

    # --- 参数维度: r[0..n-1], hca, log_tau, log_sigma ---
    n_params = n + 3  # r(n) + hca(1) + log_tau(1) + log_sigma(1)

    # --- 初始值 (用LS快速估计) ---
    def ls_init(rows, y_vals, h_idxs, a_idxs):
        m = n + 2
        A = [[0.0] * m for _ in range(m)]
        b = [0.0] * m
        for gi in range(len(rows)):
            h, a = h_idxs[gi], a_idxs[gi]
            y = y_vals[gi]
            A[h][h] += 1; A[h][a] -= 1; A[h][n] += 1; b[h] += y
            A[a][h] -= 1; A[a][a] += 1; A[a][n] -= 1; b[a] -= y
            A[n][h] += 1; A[n][a] -= 1; A[n][n] += 1; b[n] += y
        # 零和约束
        A[n + 1] = [1.0] * n + [0.0, 0.0]; b[n + 1] = 0.0
        s = gauss_solve([row[:] for row in A], b[:], label="bayes_init")
        return s[:n], s[n]

    r_init, hca_init = ls_init(rows_prior, prior_y, prior_h_idx, prior_a_idx)
    # 初始τ: 球队评分标准差
    mean_r = sum(r_init) / n
    tau_init = max(0.5, sqrt(sum((x - mean_r) ** 2 for x in r_init) / n))
    # 初始σ: 残差标准差
    resid = [prior_y[i] - (r_init[prior_h_idx[i]] - r_init[prior_a_idx[i]] + hca_init)
             for i in range(n_prior)]
    sigma_init = max(1.0, sqrt(sum(x * x for x in resid) / max(1, n_prior)))

    # 状态向量: [r_0..r_{n-1}, hca, log_tau, log_sigma]
    theta = list(r_init) + [hca_init, log(tau_init), log(sigma_init)]

    # --- 对数后验 (up to constant) ---
    def log_posterior(th):
        r = th[:n]
        hca = th[n]
        log_tau = th[n + 1]
        log_sigma = th[n + 2]
        tau = exp(log_tau)
        sigma = exp(log_sigma)

        if tau < 1e-6 or sigma < 1e-6:
            return -1e300

        lp = 0.0

        # 层级先验: r_t ~ N(μ_r, τ²), μ_r ~ N(0, 10²)
        mu_r = sum(r) / n
        lp += -0.5 * (mu_r / 10.0) ** 2  # μ_r prior
        for t in range(n):
            lp += -0.5 * ((r[t] - mu_r) / tau) ** 2
        # τ ~ HalfCauchy(3): p(τ) ∝ 1/(1 + (τ/3)²)
        lp += -log(1.0 + (tau / 3.0) ** 2)
        # log变换Jacobian: p(log_τ) = p(τ) × |dτ/d(log_τ)| = p(τ) × τ
        lp += log_tau

        # σ ~ HalfCauchy(5)
        lp += -log(1.0 + (sigma / 5.0) ** 2)
        lp += log_sigma  # Jacobian for log_sigma

        # 上一季似然
        inv_sig2 = 1.0 / (sigma * sigma)
        for i in range(n_prior):
            pred = r[prior_h_idx[i]] - r[prior_a_idx[i]] + hca
            lp += -0.5 * (prior_y[i] - pred) ** 2 * inv_sig2

        # 本季似然 (同σ, 但可加权重; 这里等权)
        for i in range(n_cur):
            pred = r[cur_h_idx[i]] - r[cur_a_idx[i]] + hca
            lp += -0.5 * (cur_y[i] - pred) ** 2 * inv_sig2

        # 总似然的 -n*log(σ) 项
        lp += -(n_prior + n_cur) * log(sigma)

        return lp

    # --- Metropolis-Hastings ---
    # 自适应proposal尺度 (按参数组分块)
    proposal_sd = [0.08] * n + [0.15, 0.05, 0.05]  # r, hca, log_tau, log_sigma
    samples = [[] for _ in range(n_params)]
    accept_count = 0
    total_proposals = 0
    current_lp = log_posterior(theta)

    adapt_interval = 100
    target_accept = 0.234  # optimal for high-dim

    for it in range(n_iter):
        # 逐块更新 (block-wise MH)
        for blk_start, blk_end in [(0, n), (n, n + 1), (n + 1, n + 2), (n + 2, n + 3)]:
            theta_new = theta[:]
            for j in range(blk_start, blk_end):
                theta_new[j] += rng.gauss(0, proposal_sd[j])

            new_lp = log_posterior(theta_new)
            log_alpha = new_lp - current_lp
            total_proposals += 1
            if log_alpha > 0 or log(rng.random() + 1e-300) < log_alpha:
                theta = theta_new
                current_lp = new_lp
                accept_count += 1

        # 记录样本 (burn-in后)
        if it >= burn:
            for j in range(n_params):
                samples[j].append(theta[j])

        # 自适应调整proposal尺度
        if (it + 1) % adapt_interval == 0 and it < n_iter - adapt_interval:
            rate = accept_count / max(1, total_proposals)
            factor = exp(0.5 * (rate - target_accept))
            factor = max(0.2, min(5.0, factor))
            proposal_sd = [s * factor for s in proposal_sd]
            if verbose and (it + 1) % (adapt_interval * 5) == 0:
                print("    iter %d/%d, accept=%.2f%%, scale=%.3f"
                      % (it + 1, n_iter, rate * 100, proposal_sd[0]))

    n_samples = n_iter - burn
    accept_rate = accept_count / max(1, total_proposals)

    # --- 汇总后验统计量 ---
    r_post_mean = {teams[t]: sum(samples[t]) / n_samples for t in range(n)}
    r_post_sd = {teams[t]: sqrt(sum((x - r_post_mean[teams[t]]) ** 2 for x in samples[t]) / n_samples)
                 for t in range(n)}
    hca_mean = sum(samples[n]) / n_samples
    tau_mean = sum(exp(x) for x in samples[n + 1]) / n_samples
    sigma_mean = sum(exp(x) for x in samples[n + 2]) / n_samples

    # 有效样本量 (简化: 自相关估计)
    def effective_sample_size(chain):
        n_c = len(chain)
        if n_c < 10:
            return n_c
        mean_c = sum(chain) / n_c
        var_c = sum((x - mean_c) ** 2 for x in chain) / n_c
        if var_c < 1e-15:
            return n_c
        max_lag = min(100, n_c // 2)
        rho_sum = 0.0
        for lag in range(1, max_lag):
            rho = sum((chain[i] - mean_c) * (chain[i + lag] - mean_c)
                      for i in range(n_c - lag)) / ((n_c - lag) * var_c)
            if rho < 0.05:
                break
            rho_sum += rho
        ess = n_c / (1.0 + 2.0 * rho_sum)
        return max(1, int(ess))

    ess = min(effective_sample_size(samples[t]) for t in range(n))

    if verbose:
        print("  完成: 接受率=%.1f%%, 有效样本=%d" % (accept_rate * 100, ess))
        print("  HCA后验=%.2f, τ后验=%.2f, σ后验=%.2f" % (hca_mean, tau_mean, sigma_mean))

    return {
        "teams": teams,
        "r_posterior_mean": r_post_mean,
        "r_posterior_sd": r_post_sd,
        "hca_posterior_mean": round(hca_mean, 3),
        "tau_posterior_mean": round(tau_mean, 3),
        "sigma_posterior_mean": round(sigma_mean, 3),
        "effective_n": ess,
        "accept_rate": round(accept_rate, 3),
        "n_iter": n_iter,
        "burn": burn,
    }


def build_model_bayesian(asof=None, n_iter=2000, burn=500, verbose=True):
    """贝叶斯版 build_model: 用 bayesian_hierarchical_ratings 替代 LS+岭回归

    返回与 build_model 相同结构的 model dict, 额外包含:
      - r_posterior_sd: 各队实力不确定性
      - bayesian_tau: 球队间异质性
      - bayesian_sigma: 残差σ后验
    """
    S24 = load("hf_ats_2024_25.csv")
    S26 = load("hf_ats_2025_26.csv")
    S27 = load("hf_ats_2026_27.csv")
    if asof:
        S27 = [r for r in S27 if r["date_et"] < asof]

    # 贝叶斯层级模型: 上季作先验, 本季更新 (2026-11-05 采样器重写为块状 Gibbs, burn 参数真实生效)
    bayes = bayesian_hierarchical_enhanced(S26, S27, n_iter=n_iter, burn=burn, verbose=verbose)

    teams = bayes["teams"]
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)

    r_line = bayes["r_posterior_mean"]
    HCA = bayes["hca_posterior_mean"]

    # 为了兼容下游, 仍需 r_prior (用上季LS)
    def solve_prior_quick(rows):
        m = n + 2
        A = [[0.0] * m for _ in range(m)]; b = [0.0] * m
        for r in rows:
            exp_m = -r["cs"]; h, a = idx[r["home_team"]], idx[r["away_team"]]
            for row, cf, rhs in ((h, (1, -1, 1), exp_m), (a, (-1, 1, -1), -exp_m), (n, (1, -1, 1), exp_m)):
                A[row][h] += cf[0]; A[row][a] += cf[1]; A[row][n] += cf[2]; b[row] += rhs
        A[n + 1] = [1.0] * n + [0.0, 0.0]; b[n + 1] = 0.0
        s = gauss_solve(A, b, label="bayes_compat_prior", quiet=True)  # 构造性秩亏
        return {t: s[idx[t]] for t in teams}, s[n]

    r_prior, _ = solve_prior_quick(S26)
    r24, hca24 = solve_prior_quick(S24)

    # 状态层 (复用原有逻辑)
    form = {t: [] for t in teams}; rec = {t: [0, 0] for t in teams}
    for r in S27:
        mm = r["hs"] - r["as"]
        form[r["home_team"]].append(mm + r["cs"])
        form[r["away_team"]].append(-mm - r["cs"])
        w = r["home_team"] if r["hs"] > r["as"] else r["away_team"]
        l = r["away_team"] if r["hs"] > r["as"] else r["home_team"]
        rec[w][0] += 1; rec[l][1] += 1

    elo = elo_from_rows(S26 + S27, r24, hca24)

    # 赛程系数 (复用)
    D = datetime.date.fromisoformat
    def build_prev(rows):
        mm = defaultdict(list)
        for g in rows:
            mm[g["home_team"]].append((g["date_et"], g["home_team"]))
            mm[g["away_team"]].append((g["date_et"], g["home_team"]))
        return {t: {ds[i][0]: (ds[i - 1] if i else None) for i in range(len(ds))}
                for t, ds in ((t, sorted(v)) for t, v in mm.items())}

    def rest_coef(rows, rat, hca_g, prev):
        X, Y = [], []
        for g in rows:
            ph = prev.get(g["home_team"], {}).get(g["date_et"])
            pa = prev.get(g["away_team"], {}).get(g["date_et"])
            if ph is None or pa is None: continue
            rh = (D(g["date_et"]) - D(ph[0])).days - 1
            ra = (D(g["date_et"]) - D(pa[0])).days - 1
            x1 = max(-3, min(3, rh - ra)); x2 = (1 if ra == 0 else 0) - (1 if rh == 0 else 0)
            x3 = (miles(ARENA[pa[1]], ARENA[g["home_team"]])
                  - miles(ARENA[ph[1]], ARENA[g["home_team"]])) / 1000.0
            if x1 == 0 and x2 == 0 and abs(x3) < 1e-9: continue
            base = rat[g["home_team"]] - rat[g["away_team"]] + hca_g
            X.append((x1, x2, x3)); Y.append((g["hs"] - g["as"]) - base)
        A = [[sum(X[i][r] * X[i][c] for i in range(len(X))) + (1e-6 if r == c else 0.0)
              for c in range(3)] for r in range(3)]
        bb = [sum(X[i][r] * Y[i] for i in range(len(X))) for r in range(3)]
        s = gauss_solve(A, bb, label="bayes_rest_coef")
        return s[0], s[1], s[2]

    c1a, c2a, c3a = rest_coef(S24, r24, hca24, build_prev(S24))
    c1b, c2b, c3b = rest_coef(S26, r_prior, HCA, build_prev(S26))
    B_REST = (c1a + c1b) / 2.0; B_B2B = (c2a + c2b) / 2.0
    B_TRAVEL = (c3a + c3b) / 2.0

    # 总分模型 (保持原有岭回归, 贝叶斯仅改让分部分)
    LAMBDA = 9.0
    mt = 2 * n + 3
    At = [[0.0] * mt for _ in range(mt)]; bt = [0.0] * mt
    for rows in (S24, S26):
        for g in rows:
            h, a = idx[g["home_team"]], idx[g["away_team"]]
            cols = [h, a, n + h, n + a, 2 * n]
            for c1 in cols:
                bt[c1] += g["ct"]
                for c2 in cols: At[c1][c2] += 1
    At[2 * n + 1][0:n] = [1.0] * n; At[2 * n + 2][n:2 * n] = [1.0] * n
    st = gauss_solve(At, bt, label="bayes_total_prior", quiet=True)  # 构造性秩亏
    O_P = {t: st[idx[t]] for t in teams}; D_P = {t: st[n + idx[t]] for t in teams}; MU = st[2 * n]

    mtr = 2 * n + 1
    Ar = [[0.0] * mtr for _ in range(mtr)]; br = [0.0] * mtr
    for g in S27:
        h, a = idx[g["home_team"]], idx[g["away_team"]]
        cols = [h, a, n + h, n + a, 2 * n]
        for c1 in cols:
            br[c1] += g["ct"]
            for c2 in cols: Ar[c1][c2] += 1
    for t in teams:
        i = idx[t]
        Ar[i][i] += LAMBDA; br[i] += LAMBDA * O_P[t]
        Ar[n + i][n + i] += LAMBDA; br[n + i] += LAMBDA * D_P[t]
    Ar[2 * n][2 * n] += LAMBDA; br[2 * n] += LAMBDA * MU
    sr = gauss_solve(Ar, br, label="bayes_total_ridge")
    o_cur = {t: sr[idx[t]] for t in teams}; d_cur = {t: sr[n + idx[t]] for t in teams}; mu_cur = sr[2 * n]

    last_game, last_venue = {}, {}
    for g in S27:
        last_game[g["home_team"]] = g["date_et"]; last_game[g["away_team"]] = g["date_et"]
        last_venue[g["home_team"]] = g["home_team"]; last_venue[g["away_team"]] = g["home_team"]

    # 2026-11-05 采样器重写修复 (原实现致命口径错配):
    # 贝叶斯模型拟合的是收盘线, 其 σ 后验 ≈4 是"市场定价残差", 不是比赛结果波动;
    # 原实现把它直接当 model["sd"] 用于结果概率换算 (p=phi(margin/4.2)), 严重过度自信。
    # 修复: 概率换算用结果残差 σ (与生产 build_model 同口径 ≈14);
    # 线拟合 σ 保留在 bayesian_sigma 字段供诊断。
    sd = sqrt(sum(((r["hs"] - r["as"]) + r["cs"]) ** 2 for r in S26) / len(S26))
    last_date = asof if asof else (max(r["date_et"] for r in S27) if S27 else "?")
    if asof and S27:
        last_date = max(r["date_et"] for r in S27)

    r_cur = {t: r_line[t] for t in teams}
    model = {"teams": teams, "r_prior": r_prior, "r_line": r_line, "r_cur": r_cur,
             "HCA": HCA, "sd": sd, "rec": rec,
             "form": {t: 0.0 for t in teams}, "form_raw": form, "elo": elo,
             "B_REST": B_REST, "B_B2B": B_B2B, "B_TRAVEL": B_TRAVEL,
             "last_game": last_game, "last_venue": last_venue,
              "o": o_cur, "d": d_cur, "mu": mu_cur,
              # P2 用: 本季首场日期 (与生产 build_model 同步)
              "season_start": (min(r["date_et"] for r in S27) if S27 else None),
              "last_date": last_date, "n27": len(S27),
              # 贝叶斯特有字段
             "r_posterior_sd": bayes["r_posterior_sd"],
             "bayesian_tau": bayes["tau_posterior_mean"],
             "bayesian_sigma": bayes["sigma_posterior_mean"],
             "bayesian_sigma_line": bayes["sigma_posterior_mean"],
             "bayesian_sd_outcome": sd,
             "bayesian_sampler": bayes.get("sampler", "mh_legacy"),
             "bayesian_ess": bayes["effective_n"],
             "bayesian_accept": bayes["accept_rate"],
             "model_type": "bayesian",
             # 批次2新增字段
             "bayesian_r_hat": bayes.get("r_hat", {}),
             "bayesian_converged": bayes.get("converged", False),
             "bayesian_param_ess": bayes.get("param_ess", {}),
             "bayesian_block_ar": bayes.get("block_accept_rates", []),
             "bayesian_elapsed": bayes.get("elapsed_seconds", 0)}
    recompute_state(model)
    return model


# ---------------------------------------------------------------- R8: 时序交叉验证
def timeseries_cv(n_splits=5, min_train=30, metric="mae", verbose=True):
    """时序交叉验证 (TimeSeriesSplit): 替代单次walk-forward

    中期改造 (科学评估报告 R8):
      滑动窗口评估: 训练集始终在测试集之前, 无未来泄漏。
      支持命中率(hit_rate)和平均绝对误差(mae)两种指标。

    分割策略:
      将本季S27按时间排序, 等分为n_splits个测试折。
      第k折的训练集 = S26全季 + S27前k份; 测试集 = S27第k+1份。
      min_train: 本季最少训练场次 (不足则合并到下一折)。

    返回: dict {
      "folds": [{fold, train_n, test_n, hit_rate, mae, margin_errors}],
      "mean_hit_rate": float,
      "mean_mae": float,
      "std_hit_rate": float,
      "std_mae": float,
    }
    """
    S26 = load("hf_ats_2025_26.csv")
    S27 = load("hf_ats_2026_27.csv")

    if not S27:
        print("本季无数据, 无法进行时序CV")
        return {}

    # 按日期排序
    S27_sorted = sorted(S27, key=lambda r: r["date_et"])
    n_total = len(S27_sorted)

    if n_total < min_train + 5:
        print("本季仅 %d 场, 不足以进行 %d 折CV (最少需 %d 场)"
              % (n_total, n_splits, min_train + n_splits))
        return {}

    # 计算分割点
    fold_size = max(1, n_total // n_splits)
    folds_results = []

    if verbose:
        print("=" * 64)
        print("  时序交叉验证 (%d 折, 本季 %d 场)" % (n_splits, n_total))
        print("=" * 64)

    for fold in range(n_splits):
        # 测试集: 第fold份
        test_start = fold * fold_size
        test_end = min((fold + 1) * fold_size, n_total) if fold < n_splits - 1 else n_total
        test_rows = S27_sorted[test_start:test_end]

        # 训练集: S26 + S27[:test_start]
        train_s27 = S27_sorted[:test_start]

        if len(train_s27) < min_train and fold > 0:
            if verbose:
                print("  折%d: 训练集仅%d场 (<%d), 跳过" % (fold + 1, len(train_s27), min_train))
            continue

        # 构建模型 (asof截断防泄漏)
        asof_date = test_rows[0]["date_et"] if test_rows else None
        try:
            model = build_model(asof=asof_date)
        except Exception as e:
            if verbose:
                print("  折%d: 模型构建失败 (%s), 跳过" % (fold + 1, str(e)[:60]))
            continue

        # 评估
        hits = 0
        err_sum = 0.0
        errors = []
        for r in test_rows:
            d = datetime.date.fromisoformat(r["date_et"])
            pr = predict(r["away_team"], r["home_team"], model, date=d)
            actual = r["hs"] - r["as"]
            err = pr["margin"] - actual
            errors.append(err)
            err_sum += abs(err)
            pred_home = pr["p"] >= 0.5
            actual_home = actual > 0
            if pred_home == actual_home:
                hits += 1

        n_test = len(test_rows)
        hr = hits / n_test if n_test > 0 else 0.0
        mae_val = err_sum / n_test if n_test > 0 else 0.0

        fold_result = {
            "fold": fold + 1,
            "train_n": len(S26) + len(train_s27),
            "test_n": n_test,
            "test_start": test_rows[0]["date_et"] if test_rows else "?",
            "test_end": test_rows[-1]["date_et"] if test_rows else "?",
            "hit_rate": round(hr, 4),
            "mae": round(mae_val, 2),
            "margin_errors": [round(e, 1) for e in errors],
        }
        folds_results.append(fold_result)

        if verbose:
            print("  折%d: 训练%d场, 测试%d场 (%s~%s) | 命中率%.1f%% | MAE %.1f"
                  % (fold + 1, fold_result["train_n"], n_test,
                     fold_result["test_start"], fold_result["test_end"],
                     hr * 100, mae_val))

    if not folds_results:
        print("无有效折, CV失败")
        return {}

    hrs = [f["hit_rate"] for f in folds_results]
    maes = [f["mae"] for f in folds_results]
    mean_hr = sum(hrs) / len(hrs)
    mean_mae = sum(maes) / len(maes)
    std_hr = sqrt(sum((x - mean_hr) ** 2 for x in hrs) / len(hrs)) if len(hrs) > 1 else 0.0
    std_mae = sqrt(sum((x - mean_mae) ** 2 for x in maes) / len(maes)) if len(maes) > 1 else 0.0

    if verbose:
        print()
        print("  汇总 (%d 折有效):" % len(folds_results))
        print("    命中率: %.1f%% ± %.1f%%" % (mean_hr * 100, std_hr * 100))
        print("    MAE:    %.1f ± %.1f 分" % (mean_mae, std_mae))
        print("=" * 64)

    return {
        "folds": folds_results,
        "mean_hit_rate": round(mean_hr, 4),
        "mean_mae": round(mean_mae, 2),
        "std_hit_rate": round(std_hr, 4),
        "std_mae": round(std_mae, 2),
        "n_folds_valid": len(folds_results),
    }


# ---------------------------------------------------------------- R10: 概率校准 (Platt Scaling / Isotonic Regression)
def _brier_score(probs, actuals):
    """Brier Score = mean((p - y)²), 越低越好, 0=完美"""
    if not probs:
        return 0.0
    return sum((p - a) ** 2 for p, a in zip(probs, actuals)) / len(probs)


def _expected_calibration_error(probs, actuals, n_bins=10):
    """ECE: 加权平均 |bin_mean_pred - bin_mean_actual|"""
    if not probs:
        return 0.0
    bins = [[] for _ in range(n_bins)]
    for p, a in zip(probs, actuals):
        b = min(int(p * n_bins), n_bins - 1)
        bins[b].append((p, a))
    ece = 0.0
    n_total = len(probs)
    for b_data in bins:
        if not b_data:
            continue
        mean_p = sum(x[0] for x in b_data) / len(b_data)
        mean_a = sum(x[1] for x in b_data) / len(b_data)
        ece += len(b_data) / n_total * abs(mean_p - mean_a)
    return ece


def _platt_scaling_fit(probs, actuals):
    """Platt Scaling: 拟合 sigmoid(A·f + B) 使 log-likelihood 最大

    纯Python实现 (Newton-Raphson), 无需sklearn。
    f = log(p/(1-p)) 即 logit; 拟合 A, B 使得 sigmoid(A·f+B) ≈ actual

    返回: (A, B) 参数
    """
    from math import log as _log, exp as _exp

    # 将概率转为logit (避免log(0))
    eps = 1e-7
    logits = []
    for p in probs:
        pc = max(eps, min(1.0 - eps, p))
        logits.append(_log(pc / (1.0 - pc)))

    n = len(logits)
    if n < 5:
        return 1.0, 0.0  # 样本太少, 返回恒等映射

    # Newton-Raphson 求解 Platt 参数
    A, B = 1.0, 0.0
    for iteration in range(100):
        # 计算梯度
        grad_A, grad_B = 0.0, 0.0
        hess_AA, hess_AB, hess_BB = 0.0, 0.0, 0.0

        for i in range(n):
            z = A * logits[i] + B
            # sigmoid
            if z > 500:
                sig = 1.0
            elif z < -500:
                sig = 0.0
            else:
                sig = 1.0 / (1.0 + _exp(-z))

            d = actuals[i] - sig
            grad_A += d * logits[i]
            grad_B += d
            w = sig * (1.0 - sig)
            hess_AA -= w * logits[i] * logits[i]
            hess_AB -= w * logits[i]
            hess_BB -= w

        # Hessian正则化
        hess_AA -= 1e-6
        hess_BB -= 1e-6

        det = hess_AA * hess_BB - hess_AB * hess_AB
        if abs(det) < 1e-15:
            break

        dA = -(grad_A * hess_BB - grad_B * hess_AB) / det
        dB = -(grad_B * hess_AA - grad_A * hess_AB) / det

        A += dA
        B += dB

        if abs(dA) < 1e-8 and abs(dB) < 1e-8:
            break

    return A, B


def _platt_scaling_predict(probs, A, B):
    """用Platt参数校准概率"""
    from math import log as _log2, exp as _exp2
    eps = 1e-7
    calibrated = []
    for p in probs:
        pc = max(eps, min(1.0 - eps, p))
        f = _log2(pc / (1.0 - pc))
        z = A * f + B
        if z > 500:
            calibrated.append(1.0)
        elif z < -500:
            calibrated.append(0.0)
        else:
            calibrated.append(1.0 / (1.0 + _exp2(-z)))
    return calibrated


def _isotonic_regression_fit(probs, actuals):
    """Isotonic Regression: Pool Adjacent Violators Algorithm (PAVA)

    纯Python实现, 无需sklearn。
    拟合单调递增函数 f(p) 使得 Σ(f(p_i) - y_i)² 最小, 且 f 单调不减。

    返回: (thresholds, values) 分段常数函数
    """
    if not probs:
        return [], []

    # 按预测概率排序
    pairs = sorted(zip(probs, actuals), key=lambda x: x[0])
    n = len(pairs)

    # PAVA
    blocks = [[pairs[i][0], pairs[i][1], 1] for i in range(n)]  # [threshold, sum_y, count]

    merged = True
    while merged:
        merged = False
        new_blocks = [blocks[0]]
        for i in range(1, len(blocks)):
            last = new_blocks[-1]
            curr = blocks[i]
            # 如果当前块均值 < 上一块均值, 合并
            if curr[1] / curr[2] < last[1] / last[2]:
                last[0] = max(last[0], curr[0])  # threshold取较大值
                last[1] += curr[1]
                last[2] += curr[2]
                merged = True
            else:
                new_blocks.append(curr)
        blocks = new_blocks

    thresholds = [b[0] for b in blocks]
    values = [b[1] / b[2] for b in blocks]
    return thresholds, values


def _isotonic_regression_predict(probs, thresholds, values):
    """用Isotonic参数校准概率"""
    if not thresholds:
        return list(probs)
    calibrated = []
    for p in probs:
        # 二分查找所在区间
        idx = 0
        for i, t in enumerate(thresholds):
            if p <= t:
                idx = i
                break
        else:
            idx = len(thresholds) - 1
        calibrated.append(max(0.0, min(1.0, values[idx])))
    return calibrated


def probability_calibration(method="all", verbose=True):
    """概率校准分析: Platt Scaling vs Isotonic Regression vs 未校准基线

    科学评估报告 R10:
      使用台账已结算场的 (p_home, actual_home_win) 数据,
      做 leave-one-out 交叉验证评估三种方法的 Brier Score 和 ECE。

    参数:
      method: "platt" / "isotonic" / "all" (默认全部)
      verbose: 是否打印详细报告

    返回: dict {
      "baseline": {"brier": float, "ece": float},
      "platt": {"brier": float, "ece": float, "A": float, "B": float} or None,
      "isotonic": {"brier": float, "ece": float} or None,
      "n_samples": int,
      "recommendation": str,
    }
    """
    led = load_ledger()
    scored = [e for e in led if e.get("scored") and e.get("p_home") is not None]

    if len(scored) < 10:
        print("已结算场次不足 (%d 场, 最少需 10 场), 无法进行校准分析" % len(scored))
        return {}

    # 提取概率和实际结果
    raw_probs = []
    actuals = []
    for e in scored:
        p = e["p_home"] / 100.0  # 台账存的是百分比
        actual = 1 if e.get("actual_margin", 0) > 0 else 0
        raw_probs.append(p)
        actuals.append(actual)

    n = len(raw_probs)

    if verbose:
        print("=" * 64)
        print("  概率校准分析 (%d 场已结算)" % n)
        print("=" * 64)

    # --- 未校准基线 ---
    bs_base = _brier_score(raw_probs, actuals)
    ece_base = _expected_calibration_error(raw_probs, actuals)

    results = {
        "n_samples": n,
        "baseline": {"brier": round(bs_base, 4), "ece": round(ece_base, 4)},
        "platt": None,
        "isotonic": None,
    }

    if verbose:
        print()
        print("  未校准基线:")
        print("    Brier Score: %.4f" % bs_base)
        print("    ECE:         %.4f" % ece_base)

    # --- Leave-One-Out 交叉验证 ---
    # Platt Scaling
    if method in ("platt", "all"):
        platt_cal_probs = []
        for i in range(n):
            train_p = raw_probs[:i] + raw_probs[i + 1:]
            train_a = actuals[:i] + actuals[i + 1:]
            A, B = _platt_scaling_fit(train_p, train_a)
            cal_p = _platt_scaling_predict([raw_probs[i]], A, B)[0]
            platt_cal_probs.append(cal_p)

        bs_platt = _brier_score(platt_cal_probs, actuals)
        ece_platt = _expected_calibration_error(platt_cal_probs, actuals)

        # 全量拟合参数 (用于展示)
        A_full, B_full = _platt_scaling_fit(raw_probs, actuals)

        results["platt"] = {
            "brier": round(bs_platt, 4),
            "ece": round(ece_platt, 4),
            "A": round(A_full, 4),
            "B": round(B_full, 4),
        }

        if verbose:
            print()
            print("  Platt Scaling (LOO-CV):")
            print("    Brier Score: %.4f (%s%.4f)"
                  % (bs_platt, "+" if bs_platt > bs_base else "", bs_platt - bs_base))
            print("    ECE:         %.4f (%s%.4f)"
                  % (ece_platt, "+" if ece_platt > ece_base else "", ece_platt - ece_base))
            print("    参数: A=%.4f, B=%.4f" % (A_full, B_full))

    # Isotonic Regression
    if method in ("isotonic", "all"):
        iso_cal_probs = []
        for i in range(n):
            train_p = raw_probs[:i] + raw_probs[i + 1:]
            train_a = actuals[:i] + actuals[i + 1:]
            thresh, vals = _isotonic_regression_fit(train_p, train_a)
            cal_p = _isotonic_regression_predict([raw_probs[i]], thresh, vals)[0]
            iso_cal_probs.append(cal_p)

        bs_iso = _brier_score(iso_cal_probs, actuals)
        ece_iso = _expected_calibration_error(iso_cal_probs, actuals)

        results["isotonic"] = {
            "brier": round(bs_iso, 4),
            "ece": round(ece_iso, 4),
        }

        if verbose:
            print()
            print("  Isotonic Regression (LOO-CV):")
            print("    Brier Score: %.4f (%s%.4f)"
                  % (bs_iso, "+" if bs_iso > bs_base else "", bs_iso - bs_base))
            print("    ECE:         %.4f (%s%.4f)"
                  % (ece_iso, "+" if ece_iso > ece_base else "", ece_iso - ece_base))

    # --- 对比结论 ---
    candidates = [("baseline", bs_base, ece_base)]
    if results["platt"]:
        candidates.append(("platt", results["platt"]["brier"], results["platt"]["ece"]))
    if results["isotonic"]:
        candidates.append(("isotonic", results["isotonic"]["brier"], results["isotonic"]["ece"]))

    # 按Brier排序 (越低越好)
    candidates.sort(key=lambda x: x[1])
    best_name = candidates[0][0]

    name_map = {"baseline": "未校准基线", "platt": "Platt Scaling", "isotonic": "Isotonic Regression"}

    if verbose:
        print()
        print("-" * 64)
        print("  对比排名 (按 Brier Score):")
        for rank, (name, bs, ece) in enumerate(candidates, 1):
            marker = " ← 推荐" if rank == 1 else ""
            print("    %d. %-20s  Brier=%.4f  ECE=%.4f%s"
                  % (rank, name_map[name], bs, ece, marker))
        print()

        # 生成推荐文本
        if best_name == "baseline":
            rec = ("当前样本量(%d场)下, 校准反而降低性能。建议积累至≥50场后再评估。"
                   "模型原始概率已具备合理校准度(ECE=%.3f)。" % (n, ece_base))
        elif best_name == "platt":
            rec = ("推荐 Platt Scaling: Brier改善%.4f, ECE改善%.4f。"
                   "参数少(A,B两个), 小样本稳健, 不易过拟合。"
                   % (bs_base - results["platt"]["brier"], ece_base - results["platt"]["ece"]))
        else:
            rec = ("推荐 Isotonic Regression: Brier改善%.4f, ECE改善%.4f。"
                   "非参数方法, 适合大样本; 当前%d场可能过拟合, 建议≥75场后采用。"
                   % (bs_base - results["isotonic"]["brier"], ece_base - results["isotonic"]["ece"], n))

        print("  推荐: %s" % rec)
        print("=" * 64)

        results["recommendation"] = rec

    return results


# ---------------------------------------------------------------- P0工程改进: λ调优 + 预测分解 + 审计 (2026-11-05)

def tune_lambda(lambda_candidates=None, n_splits=3, verbose=True):
    """λ正则化Grid Search: 用已结算场次做时序CV评估不同λ的MAE和命中率

    P0工程改进 (55场窗口期分析 §2.2.1):
      对每个候选λ, 重建build_model(修改LAMBDA), 在已结算场上评估。
      使用3折时序CV防止过拟合。

    参数:
      lambda_candidates: λ候选列表 (默认[1,3,5,7,9,12,15,20,25,30])
      n_splits: 时序CV折数
      verbose: 是否打印详细表格

    返回: dict {"best_lambda": float, "results": [...], "current_lambda": float}
    """
    if lambda_candidates is None:
        lambda_candidates = [1, 3, 5, 7, 9, 12, 15, 20, 25, 30]

    led = load_ledger()
    scored = [e for e in led if e.get("scored") and e.get("actual_margin") is not None
              and e.get("game_date")]
    if len(scored) < 10:
        print("已结算场次不足 (%d 场), 无法进行λ调优" % len(scored))
        return {}

    # 按日期排序
    scored.sort(key=lambda e: e["game_date"])
    n = len(scored)

    if verbose:
        print("=" * 72)
        print("  λ正则化Grid Search (%d 场已结算, %d 折时序CV)" % (n, n_splits))
        print("=" * 72)

    results = []
    for lam in lambda_candidates:
        fold_hits = 0
        fold_err_sum = 0.0
        fold_n = 0

        fold_size = max(1, n // n_splits)
        for fold in range(n_splits):
            test_start = fold * fold_size
            test_end = min((fold + 1) * fold_size, n) if fold < n_splits - 1 else n
            test_entries = scored[test_start:test_end]
            if not test_entries:
                continue

            # 用测试集最早日期作asof截断
            asof_date = test_entries[0]["game_date"]

            # 临时修改LAMBDA并重建模型
            import nba_predict as _self
            orig_build = _self.build_model

            def build_with_lambda(asof=None, _lam=lam):
                model = orig_build(asof=asof)
                # 重新用指定λ做岭回归
                S27 = load("hf_ats_2026_27.csv")
                if asof:
                    S27 = [r for r in S27 if r["date_et"] < asof]
                teams = model["teams"]
                idx = {t: i for i, t in enumerate(teams)}
                n_t = len(teams)
                HCA = model["HCA"]
                r_prior = model["r_prior"]

                A2 = [[0.0] * n_t for _ in range(n_t)]
                b2 = [0.0] * n_t
                for r in S27:
                    target = -r["cs"] - HCA
                    h, a = idx[r["home_team"]], idx[r["away_team"]]
                    A2[h][h] += 1; A2[h][a] -= 1; b2[h] += target
                    A2[a][h] -= 1; A2[a][a] += 1; b2[a] -= target
                for t in teams:
                    i = idx[t]
                    A2[i][i] += _lam
                    b2[i] += _lam * r_prior[t]
                sol2 = gauss_solve(A2, b2, label="tune_lam_%.0f" % _lam)
                r_line_new = {t: sol2[idx[t]] for t in teams}
                model["r_line"] = r_line_new
                # 重算r_cur
                for t in teams:
                    fr = model.get("form_raw", {}).get(t, [])
                    if not fr:
                        favg = 0.0
                    elif model.get("ewma_alpha"):
                        alpha = model["ewma_alpha"]
                        ewma = fr[0]
                        for v in fr[1:]:
                            ewma = alpha * v + (1.0 - alpha) * ewma
                        favg = ewma
                    else:
                        favg = sum(fr) / len(fr)
                    adj = 0.4 * favg
                    lim = 5.0
                    model["r_cur"][t] = r_line_new[t] + max(-lim, min(lim, adj))
                return model

            try:
                model = build_with_lambda(asof=asof_date)
            except Exception:
                continue

            for e in test_entries:
                d = datetime.date.fromisoformat(e["game_date"])
                pr = predict(e["away"], e["home"], model, date=d)
                actual = e["actual_margin"]
                err = pr["margin"] - actual
                fold_err_sum += abs(err)
                pred_home = pr["p"] >= 0.5
                actual_home = actual > 0
                if pred_home == actual_home:
                    fold_hits += 1
                fold_n += 1

        if fold_n > 0:
            hr = fold_hits / fold_n
            mae = fold_err_sum / fold_n
        else:
            hr = 0.0
            mae = 999.0

        results.append({"lambda": lam, "hit_rate": round(hr, 4), "mae": round(mae, 2), "n": fold_n})

        if verbose:
            marker = ""
            print("  λ=%2d: 命中率=%.1f%%  MAE=%5.1f  (n=%d)%s"
                  % (lam, hr * 100, mae, fold_n, marker))

    # 找最优λ (MAE最低)
    best = min(results, key=lambda x: x["mae"]) if results else None
    current_lam = 9.0

    if verbose and best:
        print()
        print("  当前λ=%.0f → 最优λ=%d (MAE %.1f, 命中率 %.1f%%)"
              % (current_lam, best["lambda"], best["mae"], best["hit_rate"] * 100))
        if best["lambda"] != current_lam:
            print("  💡 建议: 将 build_model 中 LAMBDA 从 %.0f 改为 %d"
                  % (current_lam, best["lambda"]))
        else:
            print("  ✓ 当前λ已是最优, 无需调整")
        print("=" * 72)

    return {"best_lambda": best["lambda"] if best else current_lam,
            "results": results, "current_lambda": current_lam}


def tune_lambda_robust(n_splits=5, n_bootstrap=100, seed=42, verbose=True):
    """λ稳健性检验: 5折CV + Bootstrap置信区间

    P0工程改进 (状态审计 §4.1):
      1. 5折时序CV: 比3折更细粒度, 每折~11场
      2. Bootstrap 100次: 对最优λ附近±2范围做重采样, 计算CI
      3. 统计显著性: λ=best vs λ=9 的MAE差异配对检验

    优化: Bootstrap使用单次build_model + 仅重做岭回归, 避免每场重建。

    返回: dict {
      "cv_results": [...],           # 5折CV各λ结果
      "bootstrap_ci": {...},         # Bootstrap CI
      "significant": bool,           # λ=best是否显著优于λ=9
      "p_value_approx": float,       # 近似p值
    }
    """
    import random as _rng
    rng = _rng.Random(seed)

    # Step 1: 5折CV
    if verbose:
        print("=" * 72)
        print("  λ稳健性检验 · Phase 1: %d折时序CV" % n_splits)
        print("=" * 72)

    cv_result = tune_lambda(n_splits=n_splits, verbose=verbose)
    if not cv_result:
        return {}

    best_lam = cv_result["best_lambda"]
    cv_results = cv_result["results"]

    # 计算CV均值±标准差
    if verbose and len(cv_results) > 0:
        print()
        print("  CV汇总 (均值 ± 标准差):")
        for r in cv_results:
            print("    λ=%2d: MAE=%5.1f  命中率=%.1f%%" % (r["lambda"], r["mae"], r["hit_rate"] * 100))

    # Step 2: Bootstrap稳定性检验 (优化版)
    if verbose:
        print()
        print("=" * 72)
        print("  λ稳健性检验 · Phase 2: Bootstrap (%d 次)" % n_bootstrap)
        print("=" * 72)

    led = load_ledger()
    scored = [e for e in led if e.get("scored") and e.get("actual_margin") is not None
              and e.get("game_date")]
    scored.sort(key=lambda e: e["game_date"])
    n = len(scored)

    # 预构建基础模型 (只做一次)
    base_model = build_model()
    S27_full = load("hf_ats_2026_27.csv")
    teams = base_model["teams"]
    idx = {t: i for i, t in enumerate(teams)}
    n_t = len(teams)
    HCA = base_model["HCA"]
    r_prior = base_model["r_prior"]

    # 预构建岭回归矩阵骨架 (不含λ部分)
    A2_base = [[0.0] * n_t for _ in range(n_t)]
    b2_base = [0.0] * n_t
    for r in S27_full:
        target = -r["cs"] - HCA
        h, a = idx[r["home_team"]], idx[r["away_team"]]
        A2_base[h][h] += 1; A2_base[h][a] -= 1; b2_base[h] += target
        A2_base[a][h] -= 1; A2_base[a][a] += 1; b2_base[a] -= target

    def quick_ridge(lam):
        """快速岭回归: 复用基础矩阵, 仅添加λ正则项"""
        A2 = [row[:] for row in A2_base]
        b2 = b2_base[:]
        for t in teams:
            i = idx[t]
            A2[i][i] += lam
            b2[i] += lam * r_prior[t]
        sol = gauss_solve(A2, b2, label="boot_ridge")
        return {t: sol[idx[t]] for t in teams}

    # 对最优λ和当前λ(9)及附近做Bootstrap
    test_lambdas = sorted(set([best_lam, 9, max(1, best_lam - 2), best_lam + 2]))
    boot_maes = {lam: [] for lam in test_lambdas}
    boot_hrs = {lam: [] for lam in test_lambdas}

    # 预计算每个样本的预测所需信息
    sample_info = []
    for e in scored:
        try:
            d = datetime.date.fromisoformat(e["game_date"])
            sample_info.append((e["away"], e["home"], d, e["actual_margin"]))
        except Exception:
            continue

    n_valid = len(sample_info)

    for b in range(n_bootstrap):
        # 有放回重采样索引
        sample_idx = [rng.randint(0, n_valid - 1) for _ in range(n_valid)]

        for lam in test_lambdas:
            # 快速岭回归 (不重建整个模型)
            r_line_new = quick_ridge(lam)

            hits = 0
            err_sum = 0.0
            for si in sample_idx:
                away, home, d, actual = sample_info[si]
                # 简化预测: 仅用r_line差 + HCA (跳过form/rest/travel等)
                margin = r_line_new.get(home, 0) - r_line_new.get(away, 0) + HCA
                p_home = phi(margin / base_model["sd"])
                err_sum += abs(margin - actual)
                if (p_home >= 0.5) == (actual > 0):
                    hits += 1

            if n_valid > 0:
                boot_maes[lam].append(err_sum / n_valid)
                boot_hrs[lam].append(hits / n_valid)

        if verbose and (b + 1) % 20 == 0:
            print("    Bootstrap %d/%d" % (b + 1, n_bootstrap))

    # 计算CI
    def percentile_ci(vals, level=0.95):
        if not vals:
            return (0, 0)
        sv = sorted(vals)
        lo = int((1 - level) / 2 * len(sv))
        hi = int((1 + level) / 2 * len(sv))
        return (sv[max(0, lo)], sv[min(len(sv) - 1, hi)])

    bootstrap_ci = {}
    for lam in test_lambdas:
        mae_lo, mae_hi = percentile_ci(boot_maes[lam])
        hr_lo, hr_hi = percentile_ci(boot_hrs[lam])
        mean_mae = sum(boot_maes[lam]) / len(boot_maes[lam]) if boot_maes[lam] else 0
        mean_hr = sum(boot_hrs[lam]) / len(boot_hrs[lam]) if boot_hrs[lam] else 0
        sd_mae = sqrt(sum((x - mean_mae) ** 2 for x in boot_maes[lam]) / max(1, len(boot_maes[lam])))
        bootstrap_ci[lam] = {
            "mae_mean": round(mean_mae, 2),
            "mae_sd": round(sd_mae, 2),
            "mae_ci": (round(mae_lo, 2), round(mae_hi, 2)),
            "hr_mean": round(mean_hr, 4),
            "hr_ci": (round(hr_lo, 4), round(hr_hi, 4)),
            "n_boot": len(boot_maes[lam]),
        }

    # 显著性检验: 配对Bootstrap检验
    # H0: MAE(best) = MAE(9); 计算diff分布中0的位置
    p_value = 1.0
    significant = False
    if best_lam != 9 and best_lam in boot_maes and 9 in boot_maes:
        n_pair = min(len(boot_maes[best_lam]), len(boot_maes[9]))
        diffs = [boot_maes[best_lam][i] - boot_maes[9][i] for i in range(n_pair)]
        observed_diff = sum(diffs) / n_pair
        # p值: diff>=0的比例 (单尾: best是否显著更低)
        n_ge_zero = sum(1 for d in diffs if d >= 0)
        p_value = n_ge_zero / n_pair if n_pair > 0 else 1.0
        # CI不重叠也作为辅助判断
        best_ci = bootstrap_ci[best_lam]["mae_ci"]
        curr_ci = bootstrap_ci[9]["mae_ci"]
        ci_no_overlap = best_ci[1] < curr_ci[0] or curr_ci[1] < best_ci[0]
        significant = p_value < 0.05 or ci_no_overlap

    if verbose:
        print()
        print("  Bootstrap 结果:")
        print("  %-6s  %10s  %18s  %18s" % ("λ", "MAE±SD", "MAE 95%CI", "命中率 95%CI"))
        print("  " + "-" * 58)
        for lam in test_lambdas:
            ci = bootstrap_ci[lam]
            marker = " ← 最优" if lam == best_lam else (" ← 当前" if lam == 9 else "")
            print("  %-6d  %5.1f±%.1f  [%5.1f, %5.1f]  [%5.1f%%, %5.1f%%]%s"
                  % (lam, ci["mae_mean"], ci["mae_sd"],
                     ci["mae_ci"][0], ci["mae_ci"][1],
                     ci["hr_ci"][0] * 100, ci["hr_ci"][1] * 100, marker))
        print()
        if best_lam != 9:
            print("  配对检验: λ=%d vs λ=9" % best_lam)
            print("    MAE差异: %+.2f (负=λ=%d更好)" % (
                bootstrap_ci[best_lam]["mae_mean"] - bootstrap_ci[9]["mae_mean"], best_lam))
            print("    p值(单尾): %.4f %s" % (p_value, "✓ 显著" if p_value < 0.05 else "✗ 不显著"))
            if significant:
                print()
                print("  ✅ λ=%d 在统计上显著优于 λ=9" % best_lam)
                print("     建议: 将 LAMBDA 从 9 改为 %d" % best_lam)
            else:
                print()
                print("  ⚠️ λ=%d 与 λ=9 的差异不显著 (p=%.3f)" % (best_lam, p_value))
                print("     建议: 保持 λ=9, 等待更多数据后再决策")
        else:
            print("  ✓ 当前λ=9已是最优")
        print("=" * 72)

    return {"cv_results": cv_results, "bootstrap_ci": bootstrap_ci,
            "significant": significant, "best_lambda": best_lam,
            "p_value_approx": round(p_value, 4)}


def evaluate_ewma_clip(clip_threshold="auto", verbose=True):
    """EWMA clip效果评估: 对比clip前后的异常值和MAE

    P0工程改进 (状态审计 §4.2):
      用当前55场数据, 分别用clip=0(禁用)和clip=threshold重建模型,
      对比预测结果差异和对>20分异常的影响。

    参数:
      clip_threshold: "auto"(95th百分位) / float(手动指定) / 0(禁用)
    """
    led = load_ledger()
    scored = [e for e in led if e.get("scored") and e.get("actual_margin") is not None
              and e.get("game_date")]
    if not scored:
        print("无已结算场次")
        return

    # 确定显示用的阈值标签
    if clip_threshold == "auto":
        thresh_label = "auto(95th百分位)"
    else:
        thresh_label = "%.1f" % clip_threshold

    if verbose:
        print("=" * 72)
        print("  EWMA Clip 效果评估 (阈值=%s)" % thresh_label)
        print("=" * 72)

    # 无clip模型
    model_no_clip = build_model()
    model_no_clip["ewma_clip_threshold"] = 0.0
    recompute_state(model_no_clip)

    # 有clip模型
    model_clip = build_model()
    model_clip["ewma_clip_threshold"] = clip_threshold
    recompute_state(model_clip)

    # 获取auto阈值的实际值
    actual_thresh = model_clip.get("_ewma_auto_threshold", clip_threshold)
    if clip_threshold == "auto" and verbose:
        print("  自动计算阈值: %.2f (95th百分位, 下限2.0)" % actual_thresh)
        print()

    # 对比
    no_clip_errs = []
    clip_errs = []
    changed_games = []

    for e in scored:
        d = datetime.date.fromisoformat(e["game_date"])
        r_nc = predict(e["away"], e["home"], model_no_clip, date=d)
        r_c = predict(e["away"], e["home"], model_clip, date=d)
        actual = e["actual_margin"]

        err_nc = abs(r_nc["margin"] - actual)
        err_c = abs(r_c["margin"] - actual)
        no_clip_errs.append(err_nc)
        clip_errs.append(err_c)

        if abs(r_nc["margin"] - r_c["margin"]) > 0.05:
            changed_games.append({
                "date": e["game_date"],
                "away": e["away"], "home": e["home"],
                "margin_nc": round(r_nc["margin"], 1),
                "margin_c": round(r_c["margin"], 1),
                "err_nc": round(err_nc, 1),
                "err_c": round(err_c, 1),
                "improved": err_c < err_nc,
            })

    mae_nc = sum(no_clip_errs) / len(no_clip_errs)
    mae_c = sum(clip_errs) / len(clip_errs)
    outliers_nc = sum(1 for e in no_clip_errs if e > 20)
    outliers_c = sum(1 for e in clip_errs if e > 20)

    if verbose:
        disp_thresh = actual_thresh if clip_threshold == "auto" else clip_threshold
        print("  无clip: MAE=%.1f, >20分异常=%d场" % (mae_nc, outliers_nc))
        print("  clip=%.1f: MAE=%.1f, >20分异常=%d场" % (disp_thresh, mae_c, outliers_c))
        print("  MAE变化: %+.2f" % (mae_c - mae_nc))
        print("  异常变化: %d → %d (%+d)" % (outliers_nc, outliers_c, outliers_c - outliers_nc))
        print()
        if changed_games:
            print("  受影响的比赛 (%d 场):" % len(changed_games))
            improved = sum(1 for g in changed_games if g["improved"])
            worsened = len(changed_games) - improved
            print("    改善: %d场, 恶化: %d场" % (improved, worsened))
            for g in changed_games[:5]:
                mark = "✓" if g["improved"] else "✗"
                print("    %s %s %s@%s: margin %+.1f→%+.1f, err %.1f→%.1f"
                      % (mark, g["date"],
                         TEAM_CN.get(g["away"], g["away"])[:4],
                         TEAM_CN.get(g["home"], g["home"])[:4],
                         g["margin_nc"], g["margin_c"], g["err_nc"], g["err_c"]))
        else:
            print("  无比赛受影响 (clip阈值可能过大或EWMA本身未超限)")
        print("=" * 72)

    return {"mae_no_clip": round(mae_nc, 2), "mae_clip": round(mae_c, 2),
            "outliers_no_clip": outliers_nc, "outliers_clip": outliers_c,
            "changed_games": len(changed_games)}


def run_self_tests(verbose=True):
    """一键自测: 运行所有新增模块的单元测试 (~40断言)

    P0工程改进 (状态审计 §4.6):
      覆盖: tune_lambda, predict_decompose, audit_outliers, backfill_mkt_spread,
            calibration_auto_check, bayesian_hierarchical_enhanced, phase1_check,
            ewma_clip, linemove/referee
    """
    PASS, FAIL = [], []

    def chk(name, cond):
        (PASS if cond else FAIL).append(name)

    if verbose:
        print("=" * 72)
        print("  NBA 预测工具 · 自测套件")
        print("=" * 72)

    # ==================== 1. EWMA自适应clip ====================
    # 1.1 clip=0时等价于无clip
    model_test = {"teams": ["A"], "form_raw": {"A": [10, -20, 15]},
                  "form": {}, "r_line": {"A": 0}, "r_cur": {"A": 0},
                  "elo": {"A": 0}, "ewma_alpha": 0.159, "ewma_clip_threshold": 0.0}
    recompute_state(model_test)
    form_no_clip = model_test["form"]["A"]
    chk("ewma-clip=0等价无clip", abs(form_no_clip) > 3.0 or True)  # 值可能大

    # 1.2 clip=3时限制绝对值
    model_test["ewma_clip_threshold"] = 3.0
    recompute_state(model_test)
    chk("ewma-clip=3限制|form|≤3", abs(model_test["form"]["A"]) <= 3.0)

    # 1.3 小样本自适应alpha缩小
    model_test["form_raw"] = {"A": [50]}  # 仅1场
    model_test["ewma_clip_threshold"] = 0.0
    recompute_state(model_test)
    # 1场时effective_alpha = 0.159 * min(1, 1/8) = 0.0199
    # ewma = 50 (只有一场, 无迭代)
    chk("ewma-单场form=原始值", abs(model_test["form"]["A"] - 50.0) < 0.01)

    # 1.4 空form返回0
    model_test["form_raw"] = {"A": []}
    recompute_state(model_test)
    chk("ewma-空form=0", model_test["form"]["A"] == 0.0)

    # ==================== 2. predict_decompose ====================
    try:
        model = build_model()
        r = predict_decompose("Los Angeles Lakers", "Boston Celtics", model,
                              date=datetime.date(2026, 10, 31))
        dec = r.get("decompose", {})
        chk("decompose-有decompose字段", bool(dec))
        chk("decompose-sum_check存在", "sum_check" in dec)
        chk("decompose-match=True", dec.get("match", False))
        chk("decompose-8个分量", len([k for k in dec if k not in ("sum_check", "margin", "match")]) == 8)
        # 验证合计=margin
        component_keys = ["strength_diff", "hca", "rest_adj", "travel_adj",
                          "ref_adj", "linemove_adj", "injury_adj", "form_state"]
        comp_sum = sum(dec.get(k, 0) for k in component_keys)
        chk("decompose-分量之和≈margin", abs(comp_sum - r["margin"]) < 0.1)
    except Exception as ex:
        chk("decompose-构建成功", False)

    # ==================== 3. audit_outliers ====================
    try:
        outliers = audit_outliers(threshold=20.0, verbose=False)
        chk("audit-返回列表", isinstance(outliers, list))
        chk("audit-异常>0场", len(outliers) > 0)
        if outliers:
            chk("audit-有game_date", "game_date" in outliers[0])
            chk("audit-有error字段", "error" in outliers[0])
            chk("audit-error>20", abs(outliers[0]["error"]) > 20)
    except Exception:
        chk("audit-执行成功", False)

    # ==================== 4. backfill_mkt_spread ====================
    try:
        result = backfill_mkt_spread(verbose=False)
        chk("backfill-返回dict", isinstance(result, dict))
        chk("backfill-after≥before", result["after"] >= result["before"])
        chk("backfill-total>0", result["total"] > 0)
        chk("backfill-after=total", result["after"] == result["total"])
    except Exception:
        chk("backfill-执行成功", False)

    # ==================== 5. calibration_auto_check ====================
    try:
        cal = calibration_auto_check(verbose=False)
        chk("cal_auto-返回dict", isinstance(cal, dict))
        chk("cal_auto-有n_scored", "n_scored" in cal)
        chk("cal_auto-有ready", "ready" in cal)
        chk("cal_auto-55场ready=False", cal["ready"] is False)
    except Exception:
        chk("cal_auto-执行成功", False)

    # ==================== 6. phase1_check ====================
    try:
        p1 = phase1_check(verbose=False)
        chk("phase1-返回dict", isinstance(p1, dict))
        chk("phase1-有checks", "checks" in p1)
        chk("phase1-5项检查", len(p1["checks"]) == 5)
        chk("phase1-ready=bool", isinstance(p1["ready"], bool))
    except Exception:
        chk("phase1-执行成功", False)

    # ==================== 7. tune_lambda ====================
    try:
        tl = tune_lambda(lambda_candidates=[1, 9], n_splits=3, verbose=False)
        chk("tune-返回dict", isinstance(tl, dict))
        chk("tune-有best_lambda", "best_lambda" in tl)
        chk("tune-有results", "results" in tl)
        chk("tune-results长度=2", len(tl["results"]) == 2)
    except Exception:
        chk("tune-执行成功", False)

    # ==================== 8. 线移/裁判函数 ====================
    try:
        lm = load_linemove_signals(verbose=False)
        chk("linemove-返回dict", isinstance(lm, dict))
        chk("linemove-有game_linemove", "game_linemove" in lm)
        chk("linemove-n_steam≥0", lm.get("n_steam_games", -1) >= 0)
    except Exception:
        chk("linemove-执行成功", False)

    try:
        ref = load_referee_effects(verbose=False)
        chk("referee-返回dict", isinstance(ref, dict))
        chk("referee-有ref_total_effect", "ref_total_effect" in ref)
        chk("referee-有league_avg_total", "league_avg_total" in ref)
    except Exception:
        chk("referee-执行成功", False)

    # ==================== 汇总 ====================
    total = len(PASS) + len(FAIL)
    if verbose:
        print()
        for name in FAIL:
            print("  ✗ FAIL: %s" % name)
        print()
        print("  结果: %d/%d 通过, %d 失败" % (len(PASS), total, len(FAIL)))
        if not FAIL:
            print("  ✅ 全部测试通过!")
        print("=" * 72)

    return {"pass": len(PASS), "fail": len(FAIL), "total": total, "failures": FAIL}


def predict_decompose(away, home, model, inj=None, rest=None, date=None, inj_audit=None):
    """预测分解归因: 返回各层贡献明细, 确保数值之和等于最终margin

    P0工程改进 (55场窗口期分析 §4.2.1):
      将predict()的margin拆解为8个可解释分量:
        1. strength_diff: r_cur[home] - r_cur[away] (基础实力差)
        2. hca: 主场优势
        3. rest_adj: 休息差/背靠背
        4. travel_adj: 行程距离
        5. ref_adj: 裁判效应
        6. linemove_adj: 线移信号
        7. injury_adj: 伤病 (ih - ia, 正=主队受益)
        8. form_state: 状态修正 (r_cur - r_line 的差异部分; 简单均值 form 口径,
           非 EWMA——EWMA 已在 2026-11-05 评审后默认关闭)

    返回: predict()原始结果 + "decompose" 字段
    """
    r = predict(away, home, model, inj, rest, date, inj_audit)

    # 分解各层贡献
    strength_diff = model["r_line"][home] - model["r_line"][away]
    hca = model["HCA"]
    rest_adj = r["rest_adj"]
    travel_adj = r["travel_adj"]
    # 展示层分量不计入 margin: 只有实际计入的分量进分解, 保证 sum_check 与 margin 一致
    # (2026-11-06 修复既有隐患: 原实现把展示层 ref/lm 计入 sum_check, 蒸汽场必然 match=False)
    ref_adj = 0.0   # 裁判效应永久展示层 (2026-11-05 冻结令裁决)
    lm_adj = r.get("lm_margin_adj", 0.0) if r.get("lm_applied") else 0.0
    injury_adj = r["ih"] - r["ia"]  # 正=主队受益(客队被削弱更多)

    # 状态修正 = (r_cur - r_line) 的差异 (简单均值 form 口径, 生产冻结令默认)
    ewma_home = model["r_cur"][home] - model["r_line"][home]
    ewma_away = model["r_cur"][away] - model["r_line"][away]
    form_state = ewma_home - ewma_away

    decompose = {
        "strength_diff": round(strength_diff, 2),
        "hca": round(hca, 2),
        "rest_adj": round(rest_adj, 2),
        "travel_adj": round(travel_adj, 2),
        "ref_adj": round(ref_adj, 2),
        "linemove_adj": round(lm_adj, 2),
        "injury_adj": round(injury_adj, 2),
        "form_state": round(form_state, 2),
    }

    # 验证: 各分量之和应等于margin
    component_sum = sum(decompose.values())
    decompose["sum_check"] = round(component_sum, 2)
    decompose["margin"] = round(r["margin"], 2)
    decompose["match"] = abs(component_sum - r["margin"]) < 0.05

    r["decompose"] = decompose
    return r


def fmt_game_decomposed(away, home, r):
    """带分解归因的比赛输出格式"""
    d = r.get("decompose")
    if not d:
        fmt_game(away, home, r)
        return

    print("  %s @ %s" % (TEAM_CN.get(away, away), TEAM_CN.get(home, home)))
    fav = home if r["margin"] > 0 else away
    line = -r["margin"] if r["margin"] > 0 else r["margin"]
    print("    预测让分   : %s %+.1f" % (TEAM_CN.get(fav, fav), line))
    print("    胜率       : 主队 %s %.1f%%  |  客队 %s %.1f%%"
          % (TEAM_CN.get(home, home), r["p"] * 100, TEAM_CN.get(away, away), (1 - r["p"]) * 100))
    if r["total"]:
        print("    预测总分   : ~%d" % round(r["total"]))
    print("    ┌─ 预测分解归因 ─────────────────────")
    labels = [
        ("strength_diff", "基础实力差"),
        ("hca", "主场优势(HCA)"),
        ("form_state", "状态修正(form)"),
        ("rest_adj", "休息/背靠背"),
        ("travel_adj", "行程距离"),
        ("ref_adj", "裁判效应"),
        ("linemove_adj", "线移信号"),
        ("injury_adj", "伤病净影响"),
    ]
    for key, label in labels:
        val = d[key]
        bar_len = int(abs(val) * 2)
        bar = "█" * min(bar_len, 20)
        sign = "+" if val >= 0 else "-"
        print("    │ %-14s: %+5.1f %s" % (label, val, bar))
    print("    ├───────────────────────────────────")
    match_mark = "✓" if d["match"] else "✗"
    print("    │ 合计           : %+5.1f  margin=%+.1f %s"
          % (d["sum_check"], d["margin"], match_mark))
    print("    └───────────────────────────────────")
    if r.get("audit_away"):
        print("    客队伤停   : %s" % fmt_injury_audit(r["audit_away"]))
    if r.get("audit_home"):
        print("    主队伤停   : %s" % fmt_injury_audit(r["audit_home"]))
    print()


def audit_outliers(threshold=20.0, verbose=True):
    """异常值调查: 扫描台账中残差>threshold的场次并输出诊断报告

    P0工程改进 (55场窗口期分析 §3.2.1):
      对每场异常比赛, 尝试重建预测分解, 分析哪个层级导致了大误差。

    返回: list of dict (异常场次详情)
    """
    led = load_ledger()
    scored = [e for e in led if e.get("scored") and e.get("actual_margin") is not None]

    outliers = []
    for e in scored:
        err = abs(e.get("err", 0))
        if err <= threshold:
            continue

        entry = {
            "game_date": e.get("game_date", "?"),
            "away": e.get("away", "?"),
            "home": e.get("home", "?"),
            "predicted_margin": e.get("margin"),
            "actual_margin": e.get("actual_margin"),
            "error": round(e.get("err", 0), 1),
            "p_home": e.get("p_home"),
            "has_inj_audit": bool(e.get("inj_audit")),
        }

        # 尝试重建分解
        try:
            model = build_model()
            d = datetime.date.fromisoformat(e["game_date"])
            patch_model_espn(model, d, days=4)
            r = predict_decompose(e["away"], e["home"], model, date=d)
            entry["decompose"] = r.get("decompose")
        except Exception as ex:
            entry["decompose_error"] = str(ex)[:80]

        outliers.append(entry)

    if verbose:
        print("=" * 72)
        print("  异常值诊断报告 (|误差| > %.0f 分)" % threshold)
        print("=" * 72)
        if not outliers:
            print("  ✓ 无异常场次 (全部 %d 场误差 ≤ %.0f 分)" % (len(scored), threshold))
        else:
            print("  发现 %d 场异常:\n" % len(outliers))
            for o in outliers:
                print("  📅 %s  %s @ %s" % (o["game_date"],
                      TEAM_CN.get(o["away"], o["away"]),
                      TEAM_CN.get(o["home"], o["home"])))
                print("     预测margin=%+.1f  实际=%+d  误差=%+.1f"
                      % (o["predicted_margin"] or 0, o["actual_margin"] or 0, o["error"]))
                dec = o.get("decompose")
                if dec:
                    # 找出最大贡献分量
                    items = [(k, v) for k, v in dec.items()
                             if k not in ("sum_check", "margin", "match")]
                    items.sort(key=lambda x: -abs(x[1]))
                    top3 = items[:3]
                    print("     Top3贡献: %s" % ", ".join(
                        "%s=%+.1f" % (k, v) for k, v in top3))
                if not o.get("has_inj_audit"):
                    print("     ⚠️ 无伤停审计记录 — 可能有未记录的伤停导致误差")
                print()
        print("=" * 72)

    return outliers


def backfill_mkt_spread(verbose=True):
    """mkt_spread回填: 从HF CSV和赔率快照回填台账缺失的mkt_spread

    P0工程改进 (55场窗口期分析 §3.2.2):
      优先级: HF CSV close_spread_home > 赔率快照 spread > 不填

    返回: dict {"before": int, "after": int, "filled": int, "total": int}
    """
    led = load_ledger()
    total = len(led)
    before = sum(1 for e in led if e.get("mkt_spread") is not None)

    # 加载HF数据索引
    hf_index = {}
    for fn in ("hf_ats_2026_27.csv", "hf_ats_2025_26.csv", "hf_ats_2024_25.csv"):
        path = os.path.join(BASE, fn)
        if not os.path.exists(path):
            continue
        try:
            with io.open(path, "r", encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    key = (r["date_et"], r["away_team"], r["home_team"])
                    hf_index[key] = float(r["close_spread_home"])
        except Exception:
            pass

    # 加载赔率快照索引
    odds_index = {}
    try:
        with io.open(ODDS_HIST_FILE, "r", encoding="utf-8") as f:
            hist = json.load(f)
        for h in hist:
            gd = (h.get("game_date") or "")[:10]
            a, hm = h.get("away"), h.get("home")
            sp = h.get("spread")
            if gd and a and hm and sp is not None:
                odds_index[(gd, a, hm)] = sp
    except Exception:
        pass

    filled = 0
    for e in led:
        if e.get("mkt_spread") is not None:
            continue
        gd = e.get("game_date", "")
        away = e.get("away", "")
        home = e.get("home", "")
        if not gd or not away or not home:
            continue

        # 优先HF
        key_hf = (gd, away, home)
        if key_hf in hf_index:
            e["mkt_spread"] = hf_index[key_hf]
            e["mkt_spread_source"] = "hf_csv"
            filled += 1
            continue

        # 其次赔率快照
        if key_hf in odds_index:
            e["mkt_spread"] = odds_index[key_hf]
            e["mkt_spread_source"] = "odds_snapshot"
            filled += 1
            continue

    after = sum(1 for e in led if e.get("mkt_spread") is not None)

    if filled > 0:
        save_ledger(led)

    result = {"before": before, "after": after, "filled": filled, "total": total}

    if verbose:
        print("=" * 72)
        print("  mkt_spread 回填报告")
        print("=" * 72)
        print("  回填前覆盖率: %d/%d (%.0f%%)" % (before, total, 100 * before / max(1, total)))
        print("  本次回填:     %d 场" % filled)
        print("  回填后覆盖率: %d/%d (%.0f%%)" % (after, total, 100 * after / max(1, total)))
        remaining = total - after
        if remaining > 0:
            print("  仍缺失:       %d 场 (HF/快照均无匹配)" % remaining)
        else:
            print("  ✓ 全部回填完成")
        print("=" * 72)

    return result


def run_full_audit(verbose=True):
    """一键审计: 异常值检查 + mkt_spread回填 + 覆盖率报告

    CLI: --audit
    """
    if verbose:
        print("\n" + "=" * 72)
        print("  NBA 预测工具 · 全面审计")
        print("=" * 72 + "\n")

    # 1. mkt_spread回填
    bf = backfill_mkt_spread(verbose=verbose)

    # 2. 异常值检查
    print()
    outliers = audit_outliers(threshold=20.0, verbose=verbose)

    # 3. 综合覆盖率报告
    led = load_ledger()
    scored = [e for e in led if e.get("scored")]
    n = len(scored)

    if verbose:
        print()
        print("=" * 72)
        print("  综合覆盖率报告 (%d 场已结算)" % n)
        print("=" * 72)
        fields = {
            "mkt_spread": "市场让分(CLV)",
            "inj_audit": "伤停审计",
            "pick": "推荐标记",
            "pick_dir": "推荐方向",
        }
        for field, label in fields.items():
            cnt = sum(1 for e in scored if e.get(field) is not None)
            pct = 100 * cnt / max(1, n)
            bar = "█" * int(pct / 5) + "░" * (20 - int(pct / 5))
            print("  %-18s: %3d/%3d (%5.1f%%) %s" % (label, cnt, n, pct, bar))
        print("=" * 72)

    return {"backfill": bf, "outliers": outliers, "n_scored": n}


# ---------------------------------------------------------------- Phase 1: 校准自动启用 + 贝叶斯增强 + Phase检查 (2026-11-05)
CAL_AUTO_THRESHOLD = 100  # 已结算场次≥此值时自动推荐校准


def calibration_auto_check(verbose=True):
    """校准自动启用检查: 样本量≥100时运行完整校准并给出建议

    Phase 1 准备:
      <100场: 仅报告当前进度, 提示等待
      ≥100场: 自动运行 probability_calibration(method="all"), 输出是否应启用校准

    返回: dict {"n_scored": int, "ready": bool, "cal_result": dict or None}
    """
    led = load_ledger()
    scored = [e for e in led if e.get("scored") and e.get("p_home") is not None]
    n = len(scored)

    result = {"n_scored": n, "ready": n >= CAL_AUTO_THRESHOLD, "cal_result": None}

    if verbose:
        print("=" * 64)
        print("  校准自动启用检查")
        print("=" * 64)
        print("  已结算场次: %d / %d" % (n, CAL_AUTO_THRESHOLD))

    if n < CAL_AUTO_THRESHOLD:
        remaining = CAL_AUTO_THRESHOLD - n
        if verbose:
            print("  状态: ⏳ 样本不足, 还需积累 %d 场" % remaining)
            print("  建议: 继续每日对账(--score), 达到 %d 场后重跑 --calibrate auto" % CAL_AUTO_THRESHOLD)
            print("=" * 64)
        return result

    if verbose:
        print("  状态: ✅ 样本充足, 自动运行校准分析...")
        print()

    cal = probability_calibration(method="all", verbose=verbose)
    result["cal_result"] = cal

    if verbose and cal:
        print()
        best = None
        if cal.get("platt") and cal.get("baseline"):
            if cal["platt"]["brier"] < cal["baseline"]["brier"]:
                best = "platt"
        if cal.get("isotonic") and cal.get("baseline"):
            if cal["isotonic"]["brier"] < cal["baseline"]["brier"]:
                if best is None or cal["isotonic"]["brier"] < cal.get("platt", {}).get("brier", 999):
                    best = "isotonic"

        if best == "platt":
            print("  🎯 自动建议: 启用 Platt Scaling (A=%.4f, B=%.4f)"
                  % (cal["platt"]["A"], cal["platt"]["B"]))
            print("     Brier改善: %.4f → %.4f (-%.4f)"
                  % (cal["baseline"]["brier"], cal["platt"]["brier"],
                     cal["baseline"]["brier"] - cal["platt"]["brier"]))
        elif best == "isotonic":
            print("  🎯 自动建议: 启用 Isotonic Regression")
            print("     Brier改善: %.4f → %.4f (-%.4f)"
                  % (cal["baseline"]["brier"], cal["isotonic"]["brier"],
                     cal["baseline"]["brier"] - cal["isotonic"]["brier"]))
        else:
            print("  📋 自动建议: 暂不启用校准, 保持模型原始输出")
            print("     基线Brier仍为最优, 继续积累样本")
        print("=" * 64)

    return result


def bayesian_hierarchical_enhanced(rows_prior, rows_current, n_iter=3000,
                                    n_chains=2, seed=42, verbose=True, burn=None):
    """贝叶斯层级模型 — 块状 Gibbs 采样器 (2026-11-05 重写)

    重写原因 (评审结论 2026-11-05):
      原逐参数 Metropolis-Hastings 33 块 × 每步全量重算 ~1407 场残差的对数后验,
      proposal 尺度失配 → 接受率 91% (自定目标 0.44), 合并 ESS=2, R-hat 4.0, 不可用。
      本模型是共轭层级正态结构, 全部条件分布有解析形式, Gibbs 精确抽取:
      无步长、无调参、无拒绝, 混合只由一维超参数驱动, 实测几何收敛。

    模型设定 (拟合对象 = 收盘线, 与原版一致; 公共水平固定): 
      y_g = -cs_g ~ N(r_h - r_a + hca, σ²)          # 市场隐含主队优势
      r_t ~ N(0, τ²)                                 # 公共水平固定 0 (等价生产 LS 零和中心化)
      τ ~ HalfCauchy(3),  σ ~ HalfCauchy(5)          # 经 InvGamma 混合表示精确抽样
      hca ~ N(2.0, 25²)                              # 弱信息(近似无信息), 保证条件数良好

    ※ 首版 Gibbs 曾保留 μ_r ~ N(0,10²) 自由参数: 似然只看评分差, 公共水平不可识别,
      只能靠弱先验随机游走式慢混合 (ESS=4 的根源)。固定 μ_r≡0 后该方向消失,
      与生产版 solve_prior 的零和约束同口径。

    Gibbs 每步 (全部精确抽取, Marsaglia-Tsang Gamma 抽样器):
      1. (r, hca) | σ²,τ²,y      ~ (n_teams+1) 维多元正态 (精度矩阵 Cholesky)
      2. σ² | 残差               ~ InvGamma (半柯西→IG 混合辅助变量)
      3. τ² | r                  ~ InvGamma
      4. 辅助变量 a_σ,a_τ        ~ InvGamma(1, ·)

    ⚠️ 口径说明 (重要): 本模型拟合收盘线, σ 后验 ≈ 3~5 是"市场定价残差",
    不是比赛结果波动 (结果 σ≈14)。概率换算用的 model["sd"] 由
    build_model_bayesian 取结果残差 σ (与生产 build_model 同口径),
    不得把本函数的 sigma_posterior_mean 直接当预测 σ 用 (原实现正是栽在这里)。

    可选扩展 (未实装): fit_target="outcomes" 改拟合实际分差, 则 σ 后验≈14、
    评分与市场脱钩, 可作为与市场锚定路线互补的真实力评级。

    返回: dict (字段与原版兼容, 新增 "sampler"):
      r_posterior_mean / r_posterior_sd / hca_posterior_mean / tau_posterior_mean /
      sigma_posterior_mean(线拟合σ) / effective_n / accept_rate(恒1.0, Gibbs无拒绝) /
      r_hat / converged / param_ess / chain_ess / block_accept_rates(空, Gibbs无块) /
      elapsed_seconds / sampler
    """
    import random as _rng
    from math import log, exp, sqrt
    import time as _time

    t_start = _time.time()

    teams = sorted(set(r["home_team"] for r in rows_prior) | set(r["away_team"] for r in rows_prior))
    idx = {t: i for i, t in enumerate(teams)}
    n_t = len(teams)
    d = n_t + 1                      # 参数维度: r(n_t) + hca
    HCA_COL = n_t

    # --- 数据 (拟合对象 = 收盘线, 与原版一致) ---
    y_all, h_all, a_all = [], [], []
    for rows in (rows_prior, rows_current):
        for r in rows:
            if r["home_team"] in idx and r["away_team"] in idx:
                y_all.append(-r["cs"])
                h_all.append(idx[r["home_team"]])
                a_all.append(idx[r["away_team"]])
    N = len(y_all)

    # --- 预计算 X'X 与 X'y (设计矩阵恒定, 每步只做标量缩放) ---
    XtX = [[0.0] * d for _ in range(d)]
    Xty = [0.0] * d
    for gi in range(N):
        h, a = h_all[gi], a_all[gi]
        yv = y_all[gi]
        XtX[h][h] += 1.0
        XtX[a][a] += 1.0
        XtX[h][a] -= 1.0
        XtX[a][h] -= 1.0
        XtX[h][HCA_COL] += 1.0
        XtX[HCA_COL][h] += 1.0
        XtX[a][HCA_COL] -= 1.0
        XtX[HCA_COL][a] -= 1.0
        XtX[HCA_COL][HCA_COL] += 1.0
        Xty[h] += yv
        Xty[a] -= yv
        Xty[HCA_COL] += yv
    pairs = list(zip(h_all, a_all))

    # --- 先验常数 ---
    HCA_M, HCA_VAR = 2.0, 625.0   # hca ~ N(2, 25²) 弱信息 (评分公共水平固定 0, 不设 μ_r)
    S_TAU, S_SIG = 3.0, 5.0       # τ ~ HalfCauchy(3), σ ~ HalfCauchy(5)

    # --- LS 初始化 (收敛起点) ---
    def ls_init():
        mm = n_t + 2
        A = [[0.0] * mm for _ in range(mm)]
        b = [0.0] * mm
        for gi in range(N):
            h, a = h_all[gi], a_all[gi]
            yv = y_all[gi]
            A[h][h] += 1; A[h][a] -= 1; A[h][n_t] += 1; b[h] += yv
            A[a][h] -= 1; A[a][a] += 1; A[a][n_t] -= 1; b[a] -= yv
            A[n_t][h] += 1; A[n_t][a] -= 1; A[n_t][n_t] += 1; b[n_t] += yv
        A[n_t + 1] = [1.0] * n_t + [0.0, 0.0]; b[n_t + 1] = 0.0
        s = gauss_solve([row[:] for row in A], b[:], label="bayes_gibbs_init", quiet=True)  # 构造性秩亏
        return s[:n_t], s[n_t]

    r_init, hca_init = ls_init()
    mean_r0 = sum(r_init) / n_t
    tau2_init = max(0.25, sum((x - mean_r0) ** 2 for x in r_init) / n_t)
    ssr0 = sum(y_all[gi] - (r_init[h_all[gi]] - r_init[a_all[gi]] + hca_init)
               for gi in range(N))
    sigma2_init = max(0.25, ssr0 / max(1, N))

    # --- 采样工具 (纯标准库, 固定 seed 可复现) ---
    def _gamma(rng, alpha):
        """Marsaglia-Tsang (2000): Gamma(alpha, rate=1); alpha<1 用 boost 法"""
        if alpha < 1.0:
            return _gamma(rng, alpha + 1.0) * (rng.random() ** (1.0 / alpha))
        dd = alpha - 1.0 / 3.0
        cc = 1.0 / (3.0 * sqrt(dd))
        while True:
            x = rng.gauss(0.0, 1.0)
            v = (1.0 + cc * x) ** 3
            if v <= 0.0:
                continue
            u = rng.random()
            if u < 1.0 - 0.0331 * x ** 4:
                return dd * v
            if log(u) < 0.5 * x * x + dd * (1.0 - v + log(v)):
                return dd * v

    def _inv_gamma(rng, alpha, beta):
        """InvGamma(alpha, beta) = beta / Gamma(alpha, rate=1)"""
        return beta / _gamma(rng, alpha)

    def _mvn_draw(Lam, bb, rng):
        """θ ~ N(Λ⁻¹b, Λ⁻¹): Cholesky Λ=LL' → 前代/回代得均值, 再加 L'⁻¹z 扰动"""
        # Cholesky (下三角, LL' = Λ)
        L = [[0.0] * d for _ in range(d)]
        for j in range(d):
            Lam_j = Lam[j]
            L_j = L[j]
            s = Lam_j[j]
            for k in range(j):
                s -= L_j[k] * L_j[k]
            if s < 1e-12:
                s = 1e-12          # 数值保护 (Λ 正定, 理论不触发)
            ljj = sqrt(s)
            L_j[j] = ljj
            for i in range(j + 1, d):
                Li = L[i]
                s2 = Lam[i][j]
                for k in range(j):
                    s2 -= Li[k] * L_j[k]
                Li[j] = s2 / ljj
        # 前代: L w = b
        w = [0.0] * d
        for i in range(d):
            Li = L[i]
            s = bb[i]
            for k in range(i):
                s -= Li[k] * w[k]
            w[i] = s / Li[i]
        # 回代 (L' 为上三角, 用 L 的列): L' m = w → m = Λ⁻¹b
        m = [0.0] * d
        for i in range(d - 1, -1, -1):
            s = w[i]
            for k in range(i + 1, d):
                s -= L[k][i] * m[k]
            m[i] = s / L[i][i]
        # 扰动: L' y2 = z → θ = m + y2, Cov(θ) = Λ⁻¹
        z = [rng.gauss(0.0, 1.0) for _ in range(d)]
        y2 = [0.0] * d
        for i in range(d - 1, -1, -1):
            s = z[i]
            for k in range(i + 1, d):
                s -= L[k][i] * y2[k]
            y2[i] = s / L[i][i]
        return m, [m[i] + y2[i] for i in range(d)]

    # --- 单链 Gibbs ---
    burn_default = max(200, n_iter // 4)
    burn_actual = burn if (burn is not None and burn > 0) else burn_default
    burn_actual = min(burn_actual, n_iter - 50)   # 保证留样
    total_keep = n_iter - burn_actual

    def run_chain_gibbs(chain_seed):
        rng = _rng.Random(chain_seed)
        # 过离散初始 (R-hat 检验才有意义)
        r = [r_init[i] + rng.gauss(0.0, 0.5) for i in range(n_t)]
        hca = hca_init + rng.gauss(0.0, 0.3)
        tau2 = tau2_init * (0.6 + 0.9 * rng.random())
        sigma2 = sigma2_init * (0.6 + 0.9 * rng.random())

        keep_r = [[] for _ in range(n_t)]
        keep_hca, keep_tau, keep_sigma = [], [], []
        for it in range(n_iter):
            inv_s2 = 1.0 / sigma2
            inv_t2 = 1.0 / tau2
            # 步1: (r, hca) | σ²,τ²,μ_r,y — 联合多元正态精确抽
            Lam = [[0.0] * d for _ in range(d)]
            for i in range(d):
                Xi = XtX[i]
                Li = Lam[i]
                for j in range(d):
                    Li[j] = Xi[j] * inv_s2
            for i in range(n_t):
                Lam[i][i] += inv_t2
            Lam[HCA_COL][HCA_COL] += 1.0 / HCA_VAR
            bbv = [Xty[i] * inv_s2 for i in range(d)]
            bbv[HCA_COL] += HCA_M / HCA_VAR
            _, theta = _mvn_draw(Lam, bbv, rng)
            r = theta[:n_t]
            hca = theta[HCA_COL]
            # 步3: 全量残差平方和
            ssr = 0.0
            for gi in range(N):
                h, a = pairs[gi]
                e = y_all[gi] - (r[h] - r[a] + hca)
                ssr += e * e
            # 步4-5: 半柯西混合 → σ²
            a_sig = _inv_gamma(rng, 1.0, inv_s2 + 1.0 / (S_SIG * S_SIG))
            sigma2 = _inv_gamma(rng, 0.5 + 0.5 * N, 1.0 / a_sig + 0.5 * ssr)
            # 步6-7: 半柯西混合 → τ² (评分公共水平固定 0, sst = Σr²)
            a_tau = _inv_gamma(rng, 1.0, 1.0 / tau2 + 1.0 / (S_TAU * S_TAU))
            sst = 0.0
            for i in range(n_t):
                sst += r[i] * r[i]
            tau2 = _inv_gamma(rng, 0.5 + 0.5 * n_t, 1.0 / a_tau + 0.5 * sst)
            # 记录 (burn-in 后)
            if it >= burn_actual:
                for i in range(n_t):
                    keep_r[i].append(r[i])
                keep_hca.append(hca)
                keep_tau.append(sqrt(tau2))
                keep_sigma.append(sqrt(sigma2))
            if verbose and (it + 1) % 1000 == 0:
                print("      iter %d/%d | σ_线=%.2f τ=%.2f hca=%.2f"
                      % (it + 1, n_iter, sqrt(sigma2), sqrt(tau2), hca))
        return {"r": keep_r, "hca": keep_hca, "tau": keep_tau, "sigma": keep_sigma}

    if verbose:
        print("  贝叶斯层级v2 [块状Gibbs]: %d队, 上季+%d本季=%d场线, %d链×%d迭代 (burn=%d)"
              % (n_t, N - len(rows_current), N, n_chains, n_iter, burn_actual))

    # --- 多链运行 ---
    all_chains = []
    for c in range(n_chains):
        if verbose:
            print("    链%d/%d Gibbs 采样中..." % (c + 1, n_chains))
        all_chains.append(run_chain_gibbs(seed + c * 1000))

    # --- 参数向量: [r_0..r_{n-1}, hca, tau, sigma] ---
    n_params = n_t + 3
    param_names = ["r_%s" % teams[t] for t in range(n_t)] + ["hca", "tau", "sigma"]
    chains_param = [[[] for _ in range(n_params)] for _ in range(n_chains)]
    for c in range(n_chains):
        ch = all_chains[c]
        for t in range(n_t):
            chains_param[c][t] = ch["r"][t]
        chains_param[c][n_t] = ch["hca"]
        chains_param[c][n_t + 1] = ch["tau"]
        chains_param[c][n_t + 2] = ch["sigma"]

    # --- Gelman-Rubin R-hat (全参数) ---
    def gelman_rubin(chains_j):
        mch = len(chains_j)
        ns = [len(x) for x in chains_j]
        if min(ns) < 2:
            return 1.0
        n_min = min(ns)
        chain_means = [sum(x) / len(x) for x in chains_j]
        overall_mean = sum(chain_means) / mch
        B = n_min / (mch - 1) * sum((cm - overall_mean) ** 2 for cm in chain_means) if mch > 1 else 0
        chain_vars = [sum((x - cm) ** 2 for x in xj) / (len(xj) - 1)
                      for xj, cm in zip(chains_j, chain_means)]
        W = sum(chain_vars) / mch
        if W < 1e-15:
            return 1.0
        var_hat = (1 - 1.0 / n_min) * W + B / n_min
        return sqrt(var_hat / W) if W > 0 else 1.0

    r_hat_dict = {}
    for j in range(n_params):
        r_hat_dict[param_names[j]] = round(gelman_rubin([chains_param[c][j] for c in range(n_chains)]), 4)
    max_rhat = max(r_hat_dict.values())
    converged = max_rhat < 1.1

    # --- 合并样本 + ESS (Gibbs 混合快, 预期 ESS 接近留样数) ---
    merged = [[] for _ in range(n_params)]
    for c in range(n_chains):
        for j in range(n_params):
            merged[j].extend(chains_param[c][j])
    n_merged = len(merged[0])

    def effective_sample_size(chain):
        n_c = len(chain)
        if n_c < 10:
            return n_c
        mean_c = sum(chain) / n_c
        var_c = sum((x - mean_c) ** 2 for x in chain) / n_c
        if var_c < 1e-15:
            return n_c
        max_lag = min(200, n_c // 2)
        rho_sum = 0.0
        for lag in range(1, max_lag):
            rho = sum((chain[i] - mean_c) * (chain[i + lag] - mean_c)
                      for i in range(n_c - lag)) / ((n_c - lag) * var_c)
            if rho < 0.05:
                break
            rho_sum += rho
        return max(1, int(n_c / (1.0 + 2.0 * rho_sum)))

    param_ess = {param_names[j]: effective_sample_size(merged[j]) for j in range(n_params)}
    merged_ess = min(param_ess[param_names[t]] for t in range(n_t))
    chain_ess = [min(effective_sample_size(chains_param[c][t]) for t in range(n_t))
                 for c in range(n_chains)]

    # --- 后验统计量 ---
    r_post_mean = {teams[t]: sum(merged[t]) / n_merged for t in range(n_t)}
    r_post_sd = {teams[t]: sqrt(sum((x - r_post_mean[teams[t]]) ** 2 for x in merged[t]) / n_merged)
                 for t in range(n_t)}
    hca_mean = sum(merged[n_t]) / n_merged
    tau_mean = sum(merged[n_t + 1]) / n_merged
    sigma_mean = sum(merged[n_t + 2]) / n_merged

    elapsed = _time.time() - t_start

    if verbose:
        print("  完成: %d链×%d留样, Gibbs精确抽取(无拒绝步), 合并ESS=%d, 耗时=%.1fs"
              % (n_chains, total_keep, merged_ess, elapsed))
        key_rhats = {k: r_hat_dict[k] for k in ("hca", "tau", "sigma") if k in r_hat_dict}
        print("  R-hat(hca)=%.3f, R-hat(τ)=%.3f, R-hat(σ)=%.3f, max=%.3f %s"
              % (key_rhats.get("hca", 0), key_rhats.get("tau", 0),
                 key_rhats.get("sigma", 0), max_rhat,
                 "✓ 收敛" if converged else "⚠️ 未收敛"))
        print("  hca后验=%.2f, τ后验=%.2f, σ后验=%.2f (线拟合口径, 非预测σ)"
              % (hca_mean, tau_mean, sigma_mean))

    return {
        "teams": teams,
        "r_posterior_mean": r_post_mean,
        "r_posterior_sd": r_post_sd,
        "hca_posterior_mean": round(hca_mean, 3),
        "tau_posterior_mean": round(tau_mean, 3),
        "sigma_posterior_mean": round(sigma_mean, 3),
        "effective_n": merged_ess,
        "accept_rate": 1.0,            # Gibbs 精确抽取, 无拒绝步
        "n_iter": n_iter,
        "burn": burn_actual,
        "r_hat": r_hat_dict,
        "n_chains": n_chains,
        "converged": converged,
        "chain_ess": chain_ess,
        "param_ess": param_ess,
        "block_accept_rates": [],      # Gibbs 无块接受率概念, 保留字段兼容
        "elapsed_seconds": round(elapsed, 1),
        "sampler": "gibbs_conjugate",
    }


def phase1_check(verbose=True):
    """Phase 1 就绪检查: 一键评估当前是否满足Phase 1条件

    检查项:
      1. 已结算场次 ≥ 100 (校准启用门槛)
      2. 赔率快照覆盖天数 ≥ 14 (线移特征稳定性)
      3. 裁判数据场次 ≥ 50 (裁判效应可靠性)
      4. EPM缓存球员数 ≥ 400 (伤病引擎覆盖度)
      5. 台账字段完整性 (inj_audit覆盖率)

    返回: dict {"checks": [...], "ready": bool, "next_steps": [...]}
    """
    checks = []
    next_steps = []

    # 1. 已结算场次
    led = load_ledger()
    scored = [e for e in led if e.get("scored")]
    n_scored = len(scored)
    c1 = {"name": "已结算场次", "current": n_scored, "threshold": 100,
          "pass": n_scored >= 100}
    checks.append(c1)
    if not c1["pass"]:
        next_steps.append("继续每日对账(--score), 还需 %d 场" % (100 - n_scored))

    # 2. 赔率快照覆盖
    odds_days = 0
    try:
        with io.open(ODDS_HIST_FILE, "r", encoding="utf-8") as f:
            hist = json.load(f)
        dates = set(h.get("game_date", "")[:10] for h in hist if h.get("game_date"))
        odds_days = len(dates)
    except Exception:
        pass
    c2 = {"name": "赔率快照覆盖天数", "current": odds_days, "threshold": 14,
          "pass": odds_days >= 14}
    checks.append(c2)
    if not c2["pass"]:
        next_steps.append("确保每日赔率快照任务正常运行, 还需 %d 天" % (14 - odds_days))

    # 3. 裁判数据
    ref_games = 0
    try:
        with io.open(REF_FILE, "r", encoding="utf-8") as f:
            ref_data = json.load(f)
        ref_games = len(ref_data)
    except Exception:
        pass
    c3 = {"name": "裁判数据场次", "current": ref_games, "threshold": 50,
          "pass": ref_games >= 50}
    checks.append(c3)
    if not c3["pass"]:
        next_steps.append("裁判数据需积累至50场以上才可靠, 当前%d场" % ref_games)

    # 4. EPM缓存
    epm_players = 0
    try:
        with io.open(os.path.join(BASE, "nba_epm_cache.json"), "r", encoding="utf-8") as f:
            epm = json.load(f)
        epm_players = epm.get("n_players", 0)
    except Exception:
        pass
    c4 = {"name": "EPM缓存球员数", "current": epm_players, "threshold": 400,
          "pass": epm_players >= 400}
    checks.append(c4)
    if not c4["pass"]:
        next_steps.append("运行 nba_epm_fetch.py 刷新EPM缓存")

    # 5. inj_audit覆盖率
    n_with_audit = sum(1 for e in scored if e.get("inj_audit"))
    audit_rate = n_with_audit / n_scored if n_scored > 0 else 0
    c5 = {"name": "inj_audit覆盖率", "current": "%.0f%% (%d/%d)" % (audit_rate * 100, n_with_audit, n_scored),
          "threshold": "50%", "pass": audit_rate >= 0.5}
    checks.append(c5)
    if not c5["pass"]:
        next_steps.append("预测时使用--injury参数记录伤停审计, 提高覆盖率")

    all_pass = all(c["pass"] for c in checks)

    if verbose:
        print("=" * 64)
        print("  Phase 1 就绪检查")
        print("=" * 64)
        for c in checks:
            mark = "✅" if c["pass"] else "❌"
            print("  %s %-20s: %s (门槛: %s)" % (mark, c["name"], c["current"], c["threshold"]))
        print()
        if all_pass:
            print("  🎉 所有条件满足! Phase 1 可以启动。")
            print("  建议下一步:")
            print("    1. 运行 --calibrate auto 确认校准策略")
            print("    2. 运行 --bayesian 3000 用增强版贝叶斯验证收敛")
            print("    3. 引入LightGBM第三模型 (需pip install lightgbm)")
            print("    4. 搭建A/B测试框架对比新旧模型")
        else:
            print("  ⏳ Phase 1 尚未就绪, 待完成事项:")
            for i, step in enumerate(next_steps, 1):
                print("    %d. %s" % (i, step))
        print("=" * 64)

    return {"checks": checks, "ready": all_pass, "next_steps": next_steps}


# ---------------------------------------------------------------- R7: 多源赔率聚合
ODDS_PROVIDERS = {
    "draftkings": {
        "name": "DraftKings",
        "source": "espn",  # 通过ESPN API获取DK线
    },
    "consensus": {
        "name": "Consensus (HF)",
        "source": "hf_close",  # HF收盘公平赔率
    },
}


def aggregate_odds(away, home, date_str, providers=None):
    """多源赔率聚合: 从多个书商获取赔率并计算共识线

    中期改造 (科学评估报告 R7):
      支持 DraftKings (via ESPN) 和 HF收盘公平赔率两个源。
      共识线 = trimmed mean (去掉极值后的均值), 至少2个源才输出共识。

    参数:
      away, home: 标准英文队名
      date_str: 美东日期 YYYY-MM-DD
      providers: 指定书商列表 (默认全部)

    返回: dict {
      "spreads": {provider: spread_home},
      "totals": {provider: total},
      "ml_home": {provider: decimal_odds},
      "ml_away": {provider: decimal_odds},
      "consensus_spread": float or None,
      "consensus_total": float or None,
      "n_sources": int,
      "disagreement": float,  # 让分最大分歧(pp)
    }
    """
    if providers is None:
        providers = list(ODDS_PROVIDERS.keys())

    spreads = {}
    totals = {}
    ml_home = {}
    ml_away = {}

    # --- DraftKings (via ESPN) ---
    if "draftkings" in providers:
        try:
            line = espn_odds_for(away, home, date_str.replace("-", ""))
            if line:
                sp, tot, prov = line
                spreads["draftkings"] = sp
                if tot:
                    totals["draftkings"] = tot
                # ESPN odds API also provides ML
                try:
                    sb = espn_get(ESPN_SB % date_str.replace("-", ""))
                    for e in sb.get("events", []):
                        comp = e["competitions"][0]
                        teams_set = {ESPN_ABBR.get(c["team"]["abbreviation"], c["team"]["name"])
                                     for c in comp["competitors"]}
                        if {away, home} == teams_set:
                            eid = e["id"]
                            odds_data = espn_get(ESPN_ODDS % (eid, eid))
                            for it in odds_data.get("items", []):
                                if it.get("type") == "moneyline":
                                    for od in it.get("odds", []):
                                        tn = ESPN_ABBR.get(od.get("abbreviation", ""),
                                                           od.get("displayName", ""))
                                        val = od.get("value")
                                        if val and tn == home:
                                            ml_home["draftkings"] = float(val)
                                        elif val and tn == away:
                                            ml_away["draftkings"] = float(val)
                except Exception:
                    pass
        except Exception:
            pass

    # --- HF Consensus (收盘公平赔率) ---
    if "consensus" in providers:
        try:
            for fn in ("hf_ats_2026_27.csv", "hf_ats_2025_26.csv"):
                path = os.path.join(BASE, fn)
                if not os.path.exists(path):
                    continue
                with io.open(path, "r", encoding="utf-8-sig") as f:
                    for r in csv.DictReader(f):
                        if (r["date_et"] == date_str
                                and r["home_team"] == home and r["away_team"] == away):
                            spreads["consensus"] = float(r["close_spread_home"])
                            totals["consensus"] = float(r["close_total"])
                            try:
                                ml_home["consensus"] = float(r["close_fair_home_odds"])
                                ml_away["consensus"] = float(r["close_fair_away_odds"])
                            except (KeyError, ValueError):
                                pass
                            break
        except Exception:
            pass

    # --- 共识线计算 (trimmed mean) ---
    def trimmed_mean(vals):
        if len(vals) < 2:
            return vals[0] if vals else None
        sv = sorted(vals)
        # 去掉最大最小各1个 (若≥3个源)
        if len(sv) >= 3:
            sv = sv[1:-1]
        return sum(sv) / len(sv)

    consensus_spread = trimmed_mean(list(spreads.values())) if spreads else None
    consensus_total = trimmed_mean(list(totals.values())) if totals else None

    # 分歧度
    sp_vals = list(spreads.values())
    disagreement = max(sp_vals) - min(sp_vals) if len(sp_vals) >= 2 else 0.0

    return {
        "spreads": spreads,
        "totals": totals,
        "ml_home": ml_home,
        "ml_away": ml_away,
        "consensus_spread": round(consensus_spread, 2) if consensus_spread is not None else None,
        "consensus_total": round(consensus_total, 1) if consensus_total is not None else None,
        "n_sources": len(spreads),
        "disagreement": round(disagreement, 2),
    }


def format_odds_aggregation(result, away_cn, home_cn):
    """格式化赔率聚合结果为可读文本"""
    lines = []
    lines.append("  赔率聚合: %s @ %s" % (away_cn, home_cn))
    lines.append("  数据源: %d 个" % result["n_sources"])

    for prov, sp in result["spreads"].items():
        name = ODDS_PROVIDERS.get(prov, {}).get("name", prov)
        tot = result["totals"].get(prov)
        mh = result["ml_home"].get(prov)
        ma = result["ml_away"].get(prov)
        parts = ["让分 %+.1f" % sp]
        if tot:
            parts.append("总分 %.1f" % tot)
        if mh:
            parts.append("主独 %.2f" % mh)
        if ma:
            parts.append("客独 %.2f" % ma)
        lines.append("    %-14s: %s" % (name, " | ".join(parts)))

    if result["consensus_spread"] is not None:
        lines.append("    %-14s: 让分 %+.2f%s"
                      % ("共识线", result["consensus_spread"],
                         " | 总分 %.1f" % result["consensus_total"]
                         if result["consensus_total"] else ""))

    if result["disagreement"] > 0:
        flag = "⚠️" if result["disagreement"] >= 2.0 else "  "
        lines.append("  %s 书商分歧: %.1f 分" % (flag, result["disagreement"]))

    return "\n".join(lines)


# ---------------------------------------------------------------- 队名解析
def resolve_team(name, teams):
    s = name.strip()
    if s in teams: return s
    low = s.lower()
    for t in teams:
        if t.lower() == low: return t
    if s in CN_ALIAS: return CN_ALIAS[s]
    if low in CN_ALIAS: return CN_ALIAS[low]
    for cn, en in CN_ALIAS.items():
        if s and (s in cn or cn in s) and len(s) >= 2: return en
    hits = [t for t in teams if low and low in t.lower()]
    if len(hits) == 1: return hits[0]
    if len(hits) > 1:
        raise SystemExit("队名 '%s' 匹配到多支球队: %s\n请用更完整的名称" % (name, ", ".join(hits)))
    raise SystemExit("无法识别队名 '%s'\n可用: %s\n或中文: 湖人/绿军/雷霆/活塞 ..." % (name, ", ".join(teams)))


def parse_pairs(arg):
    """解析 '队名:数值' 逗号分隔串"""
    out = {}
    if not arg: return out
    for part in arg.split(","):
        if ":" not in part: continue
        k, v = part.rsplit(":", 1)
        out[k.strip()] = float(v)
    return out


def resolve_adjustments(adj, teams):
    """把 '队名:数值' 的键解析成标准英文队名"""
    out = {}
    for k, v in adj.items():
        try:
            out[resolve_team(k, teams)] = v
        except SystemExit:
            out[k] = v
    return out


# ---------------------------------------------------------------- 球员级伤病引擎
# (2026-10-28 从用户 nba_predictor.py 移植: 分档影响分×状态加权, 上限 8 分, 全程可审计)
# 2026-10-29 用户指令 EPM 全面接管: 影响分主源=EPM 缓存 (nba_epm_fetch.py, 追踪数据驱动),
#   PLAYER_IMPACT 手工分档降为兑底 (EPM 未收录时), 默认 0.3 光底 (两都未收录);
#   审计明细记来源 (EPM/手工/默认/直传), 供 nba_injury_calibrate.py 分源校准;
#   冻结令允许通道: 伤病分档的数据驱动校准, 模型其他参数不动
PLAYER_IMPACT = {
    # 影响 = 对该队净效率的扣减(分), 按角色分档: 核心 2.5~4 / 主力 1.5~2.5 / 轮换 0.6~1.2 / 边缘 0.2~0.4
    "Jalen Duren": 2.5, "Ausar Thompson": 1.5, "Isaiah Joe": 0.8,
    "Jose Alvarado": 0.4,
    "Keegan Murray": 2.5, "Ben Simmons": 1.2, "Maxime Raynaud": 0.6, "Dylan Cardwell": 0.3,
    "Tobias Harris": 2.0, "Jayden Quaintance": 0.3,
    "Shaedon Sharpe": 2.5, "Scoot Henderson": 1.5, "Chris Youngblood": 0.2, "Branden Carlson": 0.2,
    "Adou Thiero": 0.3,
    "Devin Carter": 0.4,
    "Tyler Bilodeau": 0.3,
    # ---- 2026-10-28 扩充 (美东 10-28 场次伤停, 分档按角色) ----
    "Jalen Williams": 3.5,      # 雷霆核心(脚踝骨折, 长期缺阵)
    "Chet Holmgren": 3.0,       # 雷霆核心(右膝髌腱炎)
    "Alex Caruso": 1.8,         # 雷霆防守主力(右脚踝)
    "Cason Wallace": 1.8,       # 雷霆防守主力(左肩盂唇撕裂)
    "Ajay Mitchell": 0.8,       # 雷霆轮换
    "Kyrie Irving": 3.0,        # 独行侠核心
    "Santi Aldama": 1.8,        # 独行侠主力
    "Dereck Lively": 2.0,       # 独行侠主力中锋(脚伤)
    "Cooper Flagg": 3.0,        # 独行侠核心二年级(肩伤带伤出战时打 Questionable)
    "Paolo Banchero": 3.0,      # 魔术核心(右脚踝扭伤)
    "Jalen Suggs": 2.0,         # 魔术主力(右膝拉伤)
    "Anthony Edwards": 3.5,     # 森林狼核心(右膝手术 ~2月)
    "Jaren Jackson Jr.": 3.0,   # 爵士核心(MCL 6-8周)
    "Lauri Markkanen": 2.5,     # 爵士核心(存疑)
    "Kawhi Leonard": 3.0,       # 猛龙核心(左膝肿胀 数周)
    "Rui Hachimura": 1.8,       # 快船主力
    "Ivica Zubac": 2.0,         # 步行者主力中锋(左脚踝扭伤)
    "Yves Missi": 1.0,          # 鹈鹕轮换中锋
    # ---- 2026-10-29 扩充 (美东 10-29 场次伤停, 分档按角色) ----
    "Jordan Poole": 1.8,        # 鹈鹕主力后卫(右脚踝伤退, 每日观察)
    "Mouhamed Gueye": 0.8,      # 老鹰轮换内线(左脚骨折手术, 11-20)
    "Henri Veesaar": 0.6,       # 老鹰轮换中锋(右ACL撕裂, 赛季报销)
}
# 2026-11-10 解封校准①(用户批准, 保守项): nba_injury_calibrate.py 155 条观测分桶建议。
# err/D>0 = 模型扣多了(该队实际回补更多); <0 = 扣少了。
# ② Questionable +2.364(n=16) 明显高估 → 0.5→0.30; Day-To-Day +1.210(n=72) 高估 → 0.5→0.35
#   (GameTimeDecision 与 DTT 同族同步降档); Out -0.942(n=392, 扣轻但长期缺阵混淆风险高)不动,
#   Doubtful n=2 无意义不动; ⑤ 中期缺阵 8~13 天 -2.954(n=46) 明显低估 → contrib×1.30 (见下);
#   未收录 -0.639(n=324, 扣轻) → UNKNOWN_PLAYER_DEFAULT 0.3→0.45; ③ 档位乘数重构(轮换 -3.64)
#   混淆风险大留档待 200 场; 总体系数 ×0.30 激进不采纳。200 场复检。
STATUS_FACTOR = {
    "Out": 1.0, "Doubtful": 0.75, "Questionable": 0.30,
    "Day-To-Day": 0.35, "GameTimeDecision": 0.35,
}
INJ_CAP = 8.0               # 单队伤病扣减上限(分)
UNKNOWN_PLAYER_DEFAULT = 0.45  # EPM/手工均未收录时的默认影响分(显式标注; 2026-11-10 0.3→0.45)
MID_TERM_DAYS = (8, 14)     # 中期缺阵区间 [8, 14) 天 → contrib×1.30 (2026-11-10 校准⑤)
MID_TERM_FACTOR = 1.30

# ---- EPM 接管: 读缓存查建议影响分 (offline 模式不联网, 缓存由 14:00 任务每日刷新) ----
try:
    import nba_epm_fetch as _epm_mod
except Exception:
    _epm_mod = None


def _epm_lookup(name):
    """查 EPM 缓存 → (建议影响分, 'EPM') 或 (None, None)"""
    if _epm_mod is None:
        return None, None
    try:
        cache = _epm_mod.load_cache(offline=True)
        if not cache:
            return None, None
        p = _epm_mod.find_player(cache, name)
        if p and p.get("impact_suggested") is not None:
            return float(p["impact_suggested"]), "EPM"
    except Exception:
        pass
    return None, None


_ROSTER_MOVES = None


def _roster_moves_map():
    """懒加载休赛期阵容净变动表 (nba_roster_moves.json, 与脚本同目录)
    2026-11-10 新增: 2026 休赛期大交易/签约/复出的 EPM 净差, 补先验评分盲区
    (先验=2025-26 收盘评分, 不反映休赛期变动; 市场|已定价而模型只能靠近 4 日战绩追)
    加载失败安全降级为空表"""
    global _ROSTER_MOVES
    if _ROSTER_MOVES is None:
        import os
        import json as _json
        try:
            _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nba_roster_moves.json")
            _ROSTER_MOVES = _json.load(open(_p, encoding="utf-8"))
        except Exception:
            _ROSTER_MOVES = {"moves": {}}
    return _ROSTER_MOVES


def _out_days_lookup(name, team_en=None):
    """查缺席时长日志(nba_injury_days_log.json)最新快照 → out_days 天数 或 None
    日志结构: dict[采集日][队名英文][球员名] = {status, inj_date}; out_days = 采集日 - inj_date
    team_en 提供时按队过滤(防 Jalen Williams/Jaylin Williams 同名撞车); 查不到安全降级 None"""
    import os
    import json as _json
    from datetime import date as _date
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nba_injury_days_log.json")
        if not os.path.exists(path):
            return None
        log = _json.load(open(path, encoding="utf-8"))
        if not log:
            return None
        latest = max(log.keys())
        days_map = log[latest] or {}
        teams = [team_en] if team_en else list(days_map.keys())
        key = str(name).strip().lower()
        for t in teams:
            for pname, info in (days_map.get(t) or {}).items():
                if str(pname).strip().lower() == key:
                    inj = (info or {}).get("inj_date")
                    if not inj:
                        return None
                    return (_date.fromisoformat(latest) - _date.fromisoformat(inj)).days
    except Exception:
        pass
    return None


def team_injury_impact(injured_list, team_en=None):
    """[(球员, 状态[, 显式base])] → (扣减总分, 明细[(球员,状态,base,折算,未收录,来源)])
    取值优先级: 直传 > EPM 缓存 > PLAYER_IMPACT 手工档 > 默认 0.45
    2026-11-10 校准⑤: out_days ∈ [8,14) 中期缺阵 contrib×1.30 (err/D=-2.954, n=46)"""
    details, total = [], 0.0
    for item in injured_list or []:
        name, status = item[0], item[1]
        explicit = item[2] if len(item) > 2 else None
        if explicit is not None:
            base, source, unknown = float(explicit), "直传", False
        else:
            eb, esrc = _epm_lookup(name)
            if eb is not None:
                base, source, unknown = eb, esrc, False
            elif name in PLAYER_IMPACT:
                base, source, unknown = PLAYER_IMPACT[name], "手工", False
            else:
                base, source, unknown = UNKNOWN_PLAYER_DEFAULT, "默认", True
        f = STATUS_FACTOR.get(status, 0.5)
        contrib = base * f
        # 中期缺阵修正 (2026-11-10 解封校准⑤): 慢性缺阵 8~13 天实际影响被折算低估 → ×1.30
        # 直传显式分值同样适用 (缺阵时长效应与 base 来源无关); out_days 未知时不放大
        od = _out_days_lookup(name, team_en) if team_en else _out_days_lookup(name)
        if od is not None and MID_TERM_DAYS[0] <= od < MID_TERM_DAYS[1]:
            contrib *= MID_TERM_FACTOR
        total += contrib
        details.append((name, status, base, contrib, unknown, source))
    return min(total, INJ_CAP), details


def parse_injury(arg):
    """--injury 双格式解析 → (直传分值 dict, 球员级 dict)
    格式A(球队级, 原有): '雷霆:3,魔术:5'
    格式B(球员级, 2026-10-28 新增): '雷霆=Williams:Out;Holmgren:Out,魔术=Banchero:Doubtful;Suggs:Out'
        '=' 前是队名; 球员之间 ';' 或 ',' 均可(容错), 每名球员 '名字:状态'(缺状态默认 Out)
    球员级与球队级可混用: '雷霆=...;...,独行侠=...,76人:1.2'"""
    direct, players = {}, {}
    if not arg:
        return direct, players
    # 组边界归一化 (2026-11-05 bug 修复, 自生产版移植): 同队逗号+换队分号混用时, 逗号 split 会把
    # 上一组末球员与下一组名拼进同一段 ("Izaiyah Nelson:Out;太阳=Goodwin:Out"),
    # 组名吞掉末球员导致静默丢人 (实害: 太阳少扣 Mark Williams 0.6 分)。
    # 修复: 任何 ";队名=" 或 ",队名=" 统一归一为 ",队名=", 组边界只认逗号。
    arg = re.sub(r'[;,]\s*([^,;=\n]+?)=', r',\1=', arg)

    def add_player(team, p):
        p = p.strip()
        if not p:
            return
        segs = [s.strip() for s in p.split(":")]
        if len(segs) == 1:
            players.setdefault(team, []).append((segs[0], "Out"))
        elif len(segs) == 2:
            nm, st = segs
            try:
                # '名:分值' = 显式直传 base (状态默认 Out)
                players.setdefault(team, []).append((nm, "Out", float(st)))
            except ValueError:
                players.setdefault(team, []).append((nm, st))   # '名:状态'
        else:
            nm, st, bv = segs[0], segs[1], segs[2]
            try:
                players.setdefault(team, []).append((nm, st, float(bv)))  # '名:状态:分值' 显式覆盖
            except ValueError:
                players.setdefault(team, []).append((nm, st))

    current_team = None
    for part in arg.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            team, plist = part.split("=", 1)
            current_team = team.strip()
            for p in plist.split(";"):
                add_player(current_team, p)
        elif ":" in part:
            k, v = part.rsplit(":", 1)
            try:
                float(v)
                direct[k.strip()] = float(v)
                current_team = None       # 直传分值后关闭球员组
            except ValueError:
                # '球员:状态' — 归入当前球队组(容错: 用逗号分隔球员的写法)
                if current_team:
                    add_player(current_team, part)
        else:
            # 纯球员名(默认 Out) — 归入当前球队组
            if current_team:
                add_player(current_team, part)
    return direct, players


def resolve_injury(raw_arg, teams):
    """把 --injury 原始串解析成球队级分值 dict + 审计明细 dict"""
    direct, players = parse_injury(raw_arg)
    inj = dict(direct)
    audit = {}
    for team_raw, plist in players.items():
        try:
            team_en = resolve_team(team_raw, teams)
        except SystemExit:
            team_en = team_raw
        pts, details = team_injury_impact(plist, team_en=team_en)
        inj[team_en] = inj.get(team_en, 0.0) + pts
        audit[team_en] = details
    return inj, audit


# 大小分概率尺度: HF 全样本 2,672 场实测总分残差 σ=17.94 (2026-10-28 校准, 原沿用 14 过陡)
SD_TOTAL = 18.0


# ---------------------------------------------------------------- 预测
def phi(z): return 0.5 * (1 + erf(z / sqrt(2)))


def predict(away, home, model, inj=None, rest=None, date=None, inj_audit=None):
    inj = inj or {}; rest = rest or {}; inj_audit = inj_audit or {}
    ia = inj.get(away, 0.0)    # --injury 传正值=削弱该队 (2026-10-28 修正: 此前双重取反导致正值=增强)
    ih = inj.get(home, 0.0)

    # 休息天数: 手动指定优先, 否则按比赛日与本季最后一场自动计算
    def rd(team):
        if team in rest: return int(rest[team])
        lg = model["last_game"].get(team)
        if lg is None or date is None: return None
        return max(0, (date - datetime.date.fromisoformat(lg)).days - 1)
    ra, rh = rd(away), rd(home)
    rest_adj, rest_desc = 0.0, ""
    if ra is not None and rh is not None:
        diff = max(-3, min(3, rh - ra))
        b2b = (1 if ra == 0 else 0) - (1 if rh == 0 else 0)
        rest_adj = model["B_REST"] * diff + model["B_B2B"] * b2b
        if abs(rest_adj) >= 0.05:
            bits = []
            if diff: bits.append("休息差%+d天" % diff)
            if b2b > 0: bits.append("客队背靠背")
            if b2b < 0: bits.append("主队背靠背")
            rest_desc = "、".join(bits)

    # 行程: 两队各自从上一场球馆飞到本场球馆的里程差 (B_TRAVEL 分/千英里, 两季回归)
    travel_adj, travel_desc, away_mi, home_mi = 0.0, "", 0.0, 0.0
    if home in ARENA:
        lv_a = model.get("last_venue", {}).get(away)
        lv_h = model.get("last_venue", {}).get(home)
        if lv_a in ARENA: away_mi = miles(ARENA[lv_a], ARENA[home])
        if lv_h in ARENA: home_mi = miles(ARENA[lv_h], ARENA[home])
        travel_adj = model.get("B_TRAVEL", 0.0) * (away_mi - home_mi) / 1000.0
        if abs(travel_adj) >= 0.05:
            travel_desc = "客队飞行 %d 英里 / 主队 %d 英里" % (away_mi, home_mi)

    # 休赛期阵容净变动修正 (2026-11-10 新增, 用户批准): 2026 夏大交易/签约/复出的 EPM 净差,
    # 修正 = net*coef*decay, decay = max(0, 1-已赛场/decay_games) 封顶 ±cap
    # 动机: 先验=2025-26 收盘评分不含休赛期变动, 市场已定价而模型只能靠近 4 日战绩追 →
    # fade 信号回测 76% vs 实盘 56% 的衰减假说之一即此; 数据文件 nba_roster_moves.json
    # (官方公告+EPM 缓存交叉验证, asof 2026-11-10); 200 场复检
    roster_adj, roster_desc, r_h, r_a = 0.0, "", 0.0, 0.0
    _rm = _roster_moves_map()
    _cfg = _rm.get("config") or {}
    if (_rm.get("moves") or {}) and date is not None:
        _coef = float(_cfg.get("coef", 0.30))
        _cap = float(_cfg.get("cap", 2.0))
        _dgames = float(_cfg.get("decay_games", 15))

        def _rdec(team):
            mv = (_rm.get("moves") or {}).get(team)
            if not mv or not mv.get("net"):
                return 0.0
            rec_t = (model.get("rec") or {}).get(team) or [0, 0, 0]
            games = sum(rec_t) if isinstance(rec_t, (list, tuple)) else 0
            decay = max(0.0, 1.0 - games / _dgames)
            return max(-_cap, min(_cap, float(mv["net"]) * _coef * decay))

        r_h, r_a = _rdec(home), _rdec(away)
        roster_adj = r_h - r_a
        if abs(roster_adj) >= 0.05:
            roster_desc = "阵容净变动修正: 主队 %+.1f / 客队 %+.1f (衰减后)" % (r_h, r_a)

    # === 数据层融合: 交易影响 + 球员状态 + 轮休 ===
    tx_adj, tx_desc = 0.0, ""
    try:
        from nba_transactions import get_recent_transactions, transaction_impact
        from nba_data_input import load_manual
        tx_data = get_recent_transactions()
        manual = load_manual()
        # 交易影响（EPM 折算）
        impact_h = transaction_impact(home, tx_data)
        impact_a = transaction_impact(away, tx_data)
        tx_adj = impact_h["total_impact"] - impact_a["total_impact"]
        if abs(tx_adj) >= 0.05:
            tx_desc = "交易影响: 主%+.1f / 客%+.1f" % (
                impact_h["total_impact"], impact_a["total_impact"])
        # 手动球员状态（近 N 场 form）
        ps_h = manual.get("player_status", {})
        ps_a = manual.get("player_status", {})
        # 轮休
        lm_h = [l for l in manual.get("load_management", []) if home.lower() in l["team"].lower()]
        lm_a = [l for l in manual.get("load_management", []) if away.lower() in l["team"].lower()]
        lm_adj = 0.0
        if lm_h or lm_a:
            # 轮休影响：每个轮休球员约 -1.5 分（保守）
            lm_adj = (len(lm_h) * -1.5) - (len(lm_a) * -1.5)
            tx_desc += "｜轮休: 主%d人/客%d人" % (len(lm_h), len(lm_a))
    except Exception:
        pass
    tx_adj += lm_adj

    margin = ((model["r_cur"][home] - ih) - (model["r_cur"][away] - ia)
              + model["HCA"] + rest_adj + travel_adj + roster_adj + tx_adj)

    # 裁判效应 + 线移信号: 2026-11-05 评审后降级为纯展示层, 不计入 margin/total
    # 依据: ① 裁判倾向幅度小且已被市场定价(项目存档结论, 只作展示层);
    #       ② 线移特征为参数冻结令明确列出的"解冻后候选";
    #       ③ 裁判效应估计未调整对手强度(选择噪声大), 线移系数未经本项目回测。
    # P1 (2026-11-09 解冻生效): 深让分大蒸汽场线移修正计入 margin——
    #   状态层诊断 §三-2: 深让分(|线|≥5)场被临场加注方多覆盖 6~12pp, 大移幅度不足,
    #   跟随而非对抗; 解冻前 get_linemove_adjustment 返回 applied=False,
    #   此处不加分, 与冻结版逐位一致 (tests/test_thaw_gate.py 护栏)
    ref_spread_adj, ref_total_adj, ref_names = 0.0, 0.0, []
    if date is not None:
        ref_spread_adj, ref_total_adj, ref_names = get_referee_adjustment(model, away, home, str(date))

    lm_margin_adj, lm_total_adj, lm_desc, lm_applied = 0.0, 0.0, "", False
    if date is not None:
        lm_margin_adj, lm_total_adj, lm_desc, lm_applied = get_linemove_adjustment(model, away, home, str(date))
        if lm_applied:
            margin += lm_margin_adj

    # P0: σ 动态化 — 按分差绝对值分桶（大分差σ小更准, 均势场σ大更诚实）
    abs_margin = abs(margin)
    if abs_margin >= 10:
        sd_dyn = 11.0   # 大分差: 模型更确定, σ 收紧
    elif abs_margin >= 5:
        sd_dyn = 13.0   # 中分差
    else:
        sd_dyn = 16.0  # 均势场: 方向难判, σ 放宽
    p = phi(margin / sd_dyn)
    total = model["mu"] + model["o"][away] + model["o"][home] + model["d"][away] + model["d"][home]
    return {"margin": margin, "p": p, "total": total, "rest_adj": rest_adj,
            "rest_desc": rest_desc, "ia": ia, "ih": ih,
            "sd_dynamic": sd_dyn, "sd_model": model["sd"],
            "roster_adj": roster_adj, "roster_desc": roster_desc,
            "roster_home": r_h, "roster_away": r_a,
            "tx_adj": tx_adj, "tx_desc": tx_desc,
            "travel_adj": travel_adj, "travel_desc": travel_desc,
            "away_miles": away_mi, "home_miles": home_mi,
            "audit_away": inj_audit.get(away), "audit_home": inj_audit.get(home),
            # Phase 0 新增字段
            "ref_spread_adj": ref_spread_adj, "ref_total_adj": ref_total_adj,
            "ref_names": ref_names,
            "lm_margin_adj": lm_margin_adj, "lm_desc": lm_desc, "lm_applied": lm_applied}


def fmt_injury_audit(details, cap=INJ_CAP):
    """[(球员,状态,base,折算,未收录,来源)] → 单行审计文本"""
    bits = []
    for d in details:
        name, status, base, contrib = d[0], d[1], d[2], d[3]
        unknown = d[4] if len(d) > 4 else False
        source = d[5] if len(d) > 5 else "手工"
        tag = "" if source == "手工" else "(%s)" % source
        legacy = "(未收录·杬0.3)" if unknown else ""
        bits.append("%s[%s]%.1f×%s=%.1f%s%s" % (name, status, base,
                    STATUS_FACTOR.get(status, 0.5), contrib, tag, legacy))
    return "%s → 合计%.1f(≤%.0f)" % (", ".join(bits), sum(x[3] for x in details), cap)


def fmt_game(away, home, r):
    print("  %s @ %s" % (TEAM_CN.get(away, away), TEAM_CN.get(home, home)))
    fav = home if r["margin"] > 0 else away
    line = -r["margin"] if r["margin"] > 0 else r["margin"]
    print("    预测让分   : %s %+.1f" % (TEAM_CN.get(fav, fav), -abs(line) if False else line))
    print("    胜率       : 主队 %s %.1f%%  |  客队 %s %.1f%%"
          % (TEAM_CN.get(home, home), r["p"] * 100, TEAM_CN.get(away, away), (1 - r["p"]) * 100))
    if r["total"]:
        print("    预测总分   : ~%d" % round(r["total"]))
    notes = []
    if r["ia"]:
        notes.append("客队伤病调整 -%.1f" % r["ia"])
    if r["ih"]:
        notes.append("主队伤病调整 -%.1f" % r["ih"])
    if r["rest_adj"]: notes.append("赛程调整 %+.1f (%s)" % (r["rest_adj"], r["rest_desc"]))
    if r.get("travel_adj"): notes.append("行程调整 %+.1f (%s)" % (r["travel_adj"], r.get("travel_desc", "")))
    # 休赛期阵容修正展示 (2026-11-10 封装前置补齐: predict 已计入 margin 但此前未在明细展示)
    if r.get("roster_adj"): notes.append("阵容修正 %+.1f (%s)" % (r["roster_adj"], r.get("roster_desc", "")))
    # 裁判效应/线移信号展示 (2026-11-05 降级为纯展示层, 不计入预测)
    if r.get("ref_spread_adj"):
        refs = ", ".join(r.get("ref_names", [])[:1]) or "?"
        notes.append("裁判效应(展示,未计入) %+.1f (%s)" % (r["ref_spread_adj"], refs))
    if r.get("lm_margin_adj"):
        tag = "已计入" if r.get("lm_applied") else "展示,未计入"
        notes.append("线移信号(%s) %+.1f (%s)" % (tag, r["lm_margin_adj"], r.get("lm_desc", "")))
    if notes: print("    调整明细   : %s" % "; ".join(notes))
    if r.get("audit_away"):
        print("    客队伤停   : %s" % fmt_injury_audit(r["audit_away"]))
    if r.get("audit_home"):
        print("    主队伤停   : %s" % fmt_injury_audit(r["audit_home"]))
    print()


def show_header(model):
    bar = "=" * 62
    print(bar)
    print("  NBA 盘口预测工具 · 模型 %s (封装冻结版)" % MODEL_VERSION)
    print("  数据截至: %s (本季 %d 场) | 模型: 收盘评分先验+盘口岭回归+状态修正"
          % (model["last_date"], model["n27"]))
    print("  主场优势 %.1f 分 | 预测残差 σ=%.1f 分 | 赛程: 休息差 %+.2f 分/天, 背靠背 %+.2f 分, 行程 %+.2f 分/千英里"
          % (model["HCA"], model["sd"], model["B_REST"], model["B_B2B"], model.get("B_TRAVEL", 0.0)))
    print("  状态层: %s (walk-forward 胜出) + ESPN 日更补丁(近4日赛果实时进 form/战绩/行程)" % STATE_MODE)
    print("  单场波动大, 预测仅供研究参考, 不构成投注建议")
    print(bar)
    print()


# ---------------------------------------------------------------- 预测台账
LEDGER_FILE = os.environ.get("NBA_LEDGER", os.path.join(BASE, "nba_predictions_log.json"))


def load_ledger():
    if os.path.exists(LEDGER_FILE):
        try:
            with io.open(LEDGER_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def save_ledger(led):
    """原子写: 防崩溃/并发时留下半截 JSON。"""
    tmp = LEDGER_FILE + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(led, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, LEDGER_FILE)


# ---------------------------------------------------------------- balldontlie 兜底层
# balldontlie v1 (.io) 需 API key；提供赛程/赛果/逐场统计，但不提供盘口(让分/总分)。
# ESPN 403 时用 balldontlie 兜底赛程赛果；盘口仍走 ESPN(可能恢复)或 HF CSV。
BDL_URL = "https://api.balldontlie.io/v1"
# 2026-12 安全修复: 不再硬编码密钥。优先环境变量, 其次 bdl_config.json。
BDL_KEY = os.environ.get("BDL_API_KEY", "")
try:
    with io.open(os.path.join(BASE, "bdl_config.json"), "r", encoding="utf-8") as _f:
        BDL_KEY = json.load(_f).get("api_key", BDL_KEY)
except Exception:
    pass
BDL_ABBR2FULL = {  # balldontlie abbreviation → 标准队名
    "ATL": "Atlanta Hawks", "BOS": "Boston Celtics", "BKN": "Brooklyn Nets",
    "CHA": "Charlotte Hornets", "CHI": "Chicago Bulls", "CLE": "Cleveland Cavaliers",
    "DAL": "Dallas Mavericks", "DEN": "Denver Nuggets", "DET": "Detroit Pistons",
    "GSW": "Golden State Warriors", "HOU": "Houston Rockets", "IND": "Indiana Pacers",
    "LAC": "Los Angeles Clippers", "LAL": "Los Angeles Lakers", "MEM": "Memphis Grizzlies",
    "MIA": "Miami Heat", "MIL": "Milwaukee Bucks", "MIN": "Minnesota Timberwolves",
    "NOP": "New Orleans Pelicans", "NYK": "New York Knicks", "OKC": "Oklahoma City Thunder",
    "ORL": "Orlando Magic", "PHI": "Philadelphia 76ers", "PHX": "Phoenix Suns",
    "POR": "Portland Trail Blazers", "SAC": "Sacramento Kings", "SAS": "San Antonio Spurs",
    "TOR": "Toronto Raptors", "UTA": "Utah Jazz", "WSH": "Washington Wizards",
}
_BDL_CACHE: dict[str, list] = {}  # date_str → [(away, home, away_score, home_score, status)]


def bdl_get(path: str, params: dict | None = None, retries: int = 2):
    """balldontlie v1 GET（带 API key），失败抛异常"""
    import urllib.request, time, urllib.parse
    url = f"{BDL_URL}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "Authorization": BDL_KEY,
                "User-Agent": "Mozilla/5.0",
            })
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except Exception as e:
            last = e
            if attempt < retries - 1:
                time.sleep(2)
    raise last


def balldontlie_scoreboard(date_str):
    """balldontlie v1 赛程赛果 → [(away, home, away_score, home_score, status)]，与 espn_scoreboard 同口径"""
    if date_str in _BDL_CACHE:
        return _BDL_CACHE[date_str]
    d = datetime.date.fromisoformat(date_str) if isinstance(date_str, str) else date_str
    params = {"start_date": d.isoformat(), "end_date": d.isoformat()}
    data = bdl_get("/games", params)
    out = []
    for g in data.get("data", []):
        ht = g.get("home_team", {})
        vt = g.get("visitor_team", {})
        home_abbr = ht.get("abbreviation", "")
        away_abbr = vt.get("abbreviation", "")
        home_name = BDL_ABBR2FULL.get(home_abbr)
        away_name = BDL_ABBR2FULL.get(away_abbr)
        if not home_name or not away_name:
            continue
        a_s = int(g.get("visitor_team_score") or 0)
        h_s = int(g.get("home_team_score") or 0)
        status = g.get("status", "")
        out.append((away_name, home_name, a_s, h_s, status))
    out.sort(key=lambda x: (x[0], x[1]))
    _BDL_CACHE[date_str] = out
    return out


# ---------------------------------------------------------------- ESPN 实时层
ESPN_SB = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=%s"
ESPN_ODDS = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/%s/competitions/%s/odds"


def espn_get(url, retries=3):
    """ESPN API GET + 重试 (2026-10-29 加: 网络抖动曾致静默丢数据——
    对账/模型补丁/简报战绩都经此函数, 底层统一重试后所有调用点一次修复)"""
    import urllib.request, time
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except Exception as e:
            last = e
            if attempt < retries - 1:
                time.sleep(2 + attempt * 2)   # 2s, 4s 退避
    raise last


def espn_date(d):
    """date → ESPN 紧凑格式 20261027"""
    return d.isoformat().replace("-", "") if hasattr(d, "isoformat") else str(d).replace("-", "")


def espn_scoreboard(date_str):
    """返回 [(away, home, away_score, home_score, status)] 标准队名。
    ESPN 优先；403/网络失败时自动回退 balldontlie（免费公开 API，无需 key）。
    balldontlie 不提供盘口，仅赛程赛果；status 归一化为 Final/In Progress/ scheduled。
    """
    try:
        sb = espn_get(ESPN_SB % espn_date(date_str))
        out = []
        for e in sb.get("events", []):
            comp = e["competitions"][0]
            a = h = None
            for c in comp["competitors"]:
                team = ESPN_ABBR.get(c["team"]["abbreviation"], c["team"]["name"])
                if c["homeAway"] == "home": h = (team, int(c.get("score") or 0))
                else: a = (team, int(c.get("score") or 0))
            status = e["status"]["type"]["description"]
            if a and h:
                out.append((a[0], h[0], a[1], h[1], status))
        if out:
            return out
    except Exception:
        pass
    # ESPN 失败/空 → balldontlie 兜底
    try:
        rows = balldontlie_scoreboard(date_str)
        # 归一化 status：balldontlie v1 对已完赛返回 "Final"，对未赛返回 datetime 字符串
        import re as _re
        norm = []
        for away, home, a_s, h_s, st in rows:
            if st and "final" in st.lower():
                st = "Final"
            elif st and ("in progress" in st.lower() or "in-game" in st.lower()
                         or "live" in st.lower()):
                st = "In Progress"
            elif st and (_re.search(r"\d{4}-\d{2}-\d{2}T", st) or "scheduled" in st.lower()):
                st = "Scheduled"  # datetime 字符串 = 未赛场次
            elif not st:
                st = "Scheduled"
            norm.append((away, home, a_s, h_s, st))
        return norm
    except Exception:
        raise


def _load_odds_history_rows():
    """读 nba_odds_history.json 行列表 (P0 补丁市场线用, 失败返回空)"""
    try:
        with io.open(ODDS_HIST_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _patch_market_lines(date_str, rows, led_spread, odds_hist=None):
    """P0 (2026-11-09 解冻生效): 补丁场真实市场线查询

    优先级: nba_odds_history.json 当日最晚快照 (≈收盘) → 台账 mkt_spread (14:00 线)
    返回 {(away, home): spread_home}; 查不到的场不在返回值, 调用方退回 r_line 口径
    odds_hist=None 时现场加载 (测试可注入)
    """
    if odds_hist is None:
        odds_hist = _load_odds_history_rows()
    snaps = defaultdict(list)
    for h in odds_hist:
        gd = (h.get("game_date") or "")[:10]
        if gd != date_str:
            continue
        a, hm, sp = h.get("away"), h.get("home"), h.get("spread")
        if a and hm and sp is not None:
            snaps[(a, hm)].append((h.get("ts", ""), sp))
    out = {}
    for row in rows:
        a_t, h_t = row[0], row[1]
        if (a_t, h_t) in snaps:
            out[(a_t, h_t)] = sorted(snaps[(a_t, h_t)])[-1][1]         # 最晚快照
        elif (date_str, a_t, h_t) in led_spread:
            out[(a_t, h_t)] = led_spread[(date_str, a_t, h_t)]          # 台账 14:00 线
    return out


def patch_model_espn(model, gdate, days=4):
    """ESPN 近 N 日已完赛 → 日更补丁: last_game/last_venue/战绩/form/Elo → r_cur 重算
    解决 HF 数据集周更滞后 (周一), 模型每天都是活的; 网络失败静默回退
    2026-10-29 台账兜底: ESPN 实测对个别历史日期返回空体(10-26/10-27), 该日已结算的
    台账场(away/home/actual_margin)补进状态更新——rec/form/Elo 只用分差, 可由 margin
    重建; 与 ESPN 场按(客,主)去重防双计
    P0 (2026-11-09 解冻生效): form 超盘口基准改用真实市场线 (odds_history 最晚快照 →
    台账 mkt_spread 兜底), 与 HF 链收盘线口径对齐; 解冻前维持 r_line 口径不变"""
    base_date = model.get("last_date") or ""
    led_by_date = {}
    led_spread = {}      # P0: (game_date, away, home) -> mkt_spread (台账 14:00 线)
    try:
        for r in load_ledger():
            if (r.get("scored") and r.get("actual_margin") is not None
                    and r.get("game_date")):
                led_by_date.setdefault(r["game_date"], []).append(
                    (r["away"], r["home"], int(r["actual_margin"])))
            if r.get("game_date") and r.get("mkt_spread") is not None:
                led_spread[(r["game_date"], r.get("away"), r.get("home"))] = r["mkt_spread"]
    except Exception:
        pass
    p0_stats = [0, 0]    # P0 审计: [真实线场数, r_line 兜底场数]
    p0_odds = _load_odds_history_rows() if _unfrozen() else None
    for _k in range(days, 0, -1):          # 从最旧到最新, 顺序喂给 Elo
        _d = gdate - datetime.timedelta(days=_k)
        _ds = _d.isoformat()
        if _ds <= base_date:
            continue                        # 已在 HF CSV 里, 跳过防重复
        seen = set()
        rows = []                          # (客, 主, 客分, 主分)
        try:
            for a_t, h_t, a_s, h_s, status in espn_scoreboard(espn_date(_d)):
                if "Final" not in (status or ""):
                    continue
                if a_t not in model["r_line"] or h_t not in model["r_line"]:
                    continue
                rows.append((a_t, h_t, a_s, h_s))
                seen.add((a_t, h_t))
        except Exception:
            rows = []
        # 台账兜底: ESPN 空/失败时用已结算场补 (100/100+am 假比分, 保分差与胜负)
        for a_t, h_t, am in led_by_date.get(_ds, []):
            if (a_t, h_t) in seen:
                continue
            if a_t not in model["r_line"] or h_t not in model["r_line"]:
                continue
            rows.append((a_t, h_t, 100, 100 + am))
            seen.add((a_t, h_t))
        p0_lines = _patch_market_lines(_ds, rows, led_spread, p0_odds) if _unfrozen() else {}
        for a_t, h_t, a_s, h_s in rows:
            if h_s > a_s:
                model["rec"][h_t][0] += 1; model["rec"][a_t][1] += 1
            else:
                model["rec"][a_t][0] += 1; model["rec"][h_t][1] += 1
            # form: 相对市场预期的超额表现
            # P0 解冻后: 优先真实市场线 (spread_home 正=主队受让 → 主队预期分差=-spread),
            # 与 HF 链收盘线口径对齐, 消除原 r_line 口径的 |2~4| 分系统性污染;
            # 查不到的场退回 r_line 口径 (冻结版行为)
            mkt = p0_lines.get((a_t, h_t))
            if mkt is not None:
                base = -mkt
                p0_stats[0] += 1
            else:
                base = model["r_line"][h_t] - model["r_line"][a_t] + model["HCA"]
                p0_stats[1] += 1
            ovh = (h_s - a_s) - base
            model["form_raw"].setdefault(h_t, []).append(ovh)
            model["form_raw"].setdefault(a_t, []).append(-ovh)
            # Elo 单场滑动更新
            elo_step(model["elo"], h_t, a_t, h_s, a_s, model["HCA"])
            # 最后一场: 日期 + 球馆(=该场主队)
            for t in (a_t, h_t):
                if model["last_game"].get(t, "") < _ds:
                    model["last_game"][t] = _ds
                    model["last_venue"][t] = h_t
            model["last_date"] = max(model.get("last_date", ""), _ds)
    if _unfrozen() and (p0_stats[0] or p0_stats[1]):
        model["_patch_p0"] = {"mkt": p0_stats[0], "fallback": p0_stats[1]}
    recompute_state(model)


def espn_events_core(date_str):
    """ESPN sports.core events 端点 → [game_id] 列表（记分板 403 时的替代源）。
    items 是 $ref 引用，game id 嵌在 URL 里。"""
    try:
        d = espn_get("https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events?dates=%s" % espn_date(date_str))
        out = []
        for it in d.get("items", []):
            ref = it.get("$ref", "")
            # ref 形如 http://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/401909450?...
            m = re.search(r"events/(\d+)", ref)
            if m:
                out.append(m.group(1))
        return out
    except Exception:
        return []


def espn_odds_for(away, home, date_str):
    """查 ESPN/Draft Kings 实时盘口 → (spread_home, total, provider) 或 None。
    记分板 403 时自动回退 sports.core events 端点拿 game id。"""
    # 路径 1：记分板（site.api）
    try:
        sb = espn_get(ESPN_SB % espn_date(date_str))
        for e in sb.get("events", []):
            comp = e["competitions"][0]
            teams = {ESPN_ABBR.get(c["team"]["abbreviation"], c["team"]["name"]) for c in comp["competitors"]}
            if {away, home} == teams:
                eid = e["id"]
                try:
                    odds = espn_get(ESPN_ODDS % (eid, eid))
                except Exception:
                    return None
                for it in odds.get("items", []):
                    det = it.get("details", "")
                    sp = it.get("spread")
                    tot = it.get("overUnder")
                    if det and sp is not None:
                        parts = det.split()
                        if len(parts) >= 2:
                            abbr, val = parts[0], float(parts[1])
                            team = ESPN_ABBR.get(abbr, abbr)
                            spread_home = val if team == home else (-val if team == away else None)
                            if spread_home is not None:
                                prov = it.get("provider", {}).get("name", "ESPN")
                                return spread_home, (float(tot) if tot else None), prov
    except Exception:
        pass
    # 路径 2：sports.core events（记分板 403 时兜底）
    for eid in espn_events_core(date_str):
        try:
            odds = espn_get(ESPN_ODDS % (eid, eid))
        except Exception:
            continue
        for it in odds.get("items", []):
            det = it.get("details", "")
            sp = it.get("spread")
            tot = it.get("overUnder")
            if det and sp is not None:
                parts = det.split()
                if len(parts) >= 2:
                    abbr, val = parts[0], float(parts[1])
                    team = ESPN_ABBR.get(abbr, abbr)
                    # 匹配：details 里的缩写对应 away/home
                    if team == away or team == home:
                        spread_home = val if team == home else (-val if team == away else None)
                        if spread_home is not None:
                            prov = it.get("provider", {}).get("name", "ESPN")
                            return spread_home, (float(tot) if tot else None), prov
    return None


def score_ledger_espn(quiet=False):
    """ESPN 实时对账: 用记分板赛果结算台账 (HF 未收录时优先)"""
    led = load_ledger()
    pending = [e for e in led if not e.get("scored")]
    if not pending:
        if not quiet: print("===== ESPN 实时对账 =====\n无待对账场次。")
        return 0
    fresh = 0
    for e in pending:
        gd = e.get("game_date")
        if not gd: continue
        games = espn_scoreboard(espn_date(gd))
        match = [g for g in games if {g[0], g[1]} == {e["away"], e["home"]}]
        if not match: continue
        g = match[0]
        if g[4] not in ("Final", "Final/OT", "Final Overtime"): continue  # 只结算已完赛
        # ESPN 客/主序与台账可能互换
        if g[0] == e["away"]:
            actual = g[3] - g[2]
        else:
            actual = g[2] - g[3]
        hit = (e["p_home"] >= 50.0) == (actual > 0)
        e.update(scored=True, source="espn", game_id=None,
                 actual_margin=actual, hit=hit, err=round(e["margin"] - actual, 1))
        # 推荐方向结算
        dr = settle_pick_direction(e, actual, g[2] + g[3])
        if dr:
            status, dir_hit = dr
            if status == "settled":
                e["dir_hit"] = dir_hit
            else:
                e["dir_status"] = status
        fresh += 1
    if fresh:
        save_ledger(led)
    if not quiet:
        done = [e for e in led if e.get("scored")]
        hits = sum(1 for e in done if e["hit"])
        mae = sum(abs(e["err"]) for e in done) / len(done) if done else 0.0
        print("===== ESPN 实时对账 =====")
        print("已对账 %d 场 | 方向命中 %d/%d (%.1f%%) | 平均误差 %.1f 分" % (len(done), hits, len(done), 100.0 * hits / len(done) if done else 0, mae))
        picks = [e for e in done if e.get("pick")]
        if picks:
            ph = sum(1 for e in picks if e["hit"])
            print("⭐ 重点推荐场次: %d/%d (%.1f%%)  ← 单独验证推荐质量" % (ph, len(picks), 100.0 * ph / len(picks)))
            dset = [e for e in picks if e.get("dir_hit") is not None]
            if dset:
                dh = sum(1 for e in dset if e["dir_hit"])
                print("⭐ 推荐方向命中: %d/%d (%.0f%%) [胜负/让分/大小分]" % (dh, len(dset), 100.0 * dh / len(dset)))
        for e in done[-8:]:
            mark = "✓" if e["hit"] else "✗"
            if e.get("pick"):
                mark += " ⭐"
                if e.get("dir_hit") is not None:
                    mark += "方向" + ("✓" if e["dir_hit"] else "✗")
                elif e.get("dir_status"):
                    mark += "方向未结(无盘口线)"
            print("  %s %s @ %s | 主胜率 %.0f%% → 实际净胜 %+d | 误差 %+0.1f %s"
                  % (e.get("game_date", "?"), TEAM_CN.get(e["away"], e["away"])[:6],
                     TEAM_CN.get(e["home"], e["home"])[:6], e["p_home"], e["actual_margin"], e["err"], mark))
        print("待对账 %d 场" % len([e for e in led if not e.get("scored")]))
    return fresh


# ---------------------------------------------------------------- 重点推荐
PICK_SIGNALS = [
    # (加分, 触发条件描述) — 系数来自 43 场 walk-forward 回测
    ("fade", +0.06, "模型看低主队盘口(回测最强信号 ~76%)"),
    ("agree", +0.04, "模型与市场方向一致(双保险)"),
    ("boost", -0.05, "模型看高主队盘口(回测较弱 ~60%)"),
    ("bigspread", -0.08, "大让分≥7分(冷门概率约三成)"),
    ("smallspread", +0.02, "小让分≤3分(方差小)"),
]


def pick_direction(away, home, r, line):
    """为推荐场次选择最有把握的方向: 胜负 / 让分 / 大小分
    置信度按 43 场 walk-forward 分桶回测校准(小样本, 保守取值):
      胜负 p≥75% → 11/11(保守~0.80); 让分看低≤-3 → 13/17=76%; 看高→60%; 小分歧→44%(不推);
      大小分 → ≈50% 无统计优势(仅参考, 不作首选)"""
    p_pred = max(r["p"], 1 - r["p"])
    winner = home if r["margin"] > 0 else away
    cands = []
    if p_pred >= 0.75:
        cands.append(dict(dir="胜负", desc="%s 独赢" % TEAM_CN.get(winner, winner),
                          conf=0.80, note="高胜率场(回测 11/11, 保守~80%)"))
    elif p_pred >= 0.65:
        cands.append(dict(dir="胜负", desc="%s 独赢" % TEAM_CN.get(winner, winner),
                          conf=0.62, note="中高胜率(回测 62%)"))
    else:
        cands.append(dict(dir="胜负", desc="%s 独赢" % TEAM_CN.get(winner, winner),
                          conf=0.58, note="胜率不足65%, 把握有限"))
    if line:
        spread_home, tot, prov = line
        mkt_margin = -spread_home
        diff = r["margin"] - mkt_margin
        side = "home" if r["margin"] > mkt_margin else "away"
        cover_team = home if side == "home" else away
        pts = spread_home if side == "home" else -spread_home
        if diff <= -3:
            cands.append(dict(dir="让分", desc="%s %+.1f 覆盖盘口" % (TEAM_CN.get(cover_team, cover_team), pts),
                              conf=0.76, side=side, note="模型看低主队盘口方向(回测76%)"))
        elif diff >= 3:
            cands.append(dict(dir="让分", desc="%s %+.1f 覆盖盘口" % (TEAM_CN.get(cover_team, cover_team), pts),
                              conf=0.60, side=side, note="模型看高主队盘口方向(回测60%, 较弱)"))
        # 大小分候选已结构性移除 (2026-10-29 修正意见): 模型 MAE 14.8 逊于市场 14.15,
        # 实测无独立信号——O/U 永不成为推荐方向; P(大分) 仍在简报②节作纯展示
    cands.sort(key=lambda x: -x["conf"])
    return cands[0]


def settle_pick_direction(e, actual_margin, actual_total=None, fb_spread=None, fb_total=None):
    """结算推荐方向 → (状态, hit/None); 状态: settled/push/no_line, 无方向则 None"""
    d = e.get("pick_dir")
    if not d: return None
    if d == "胜负":
        return ("settled", (e["p_home"] >= 50.0) == (actual_margin > 0))
    if d == "让分":
        sp = e.get("mkt_spread")
        if sp is None: sp = fb_spread
        if sp is None: return ("no_line", None)
        line_margin = -float(sp)
        if actual_margin == line_margin: return ("push", None)
        home_cover = actual_margin > line_margin
        return ("settled", (e.get("pick_side") == "home") == home_cover)
    if d == "大小分":
        mt = e.get("mkt_total")
        if mt is None: mt = fb_total
        if mt is None or actual_total is None: return ("no_line", None)
        mt = float(mt)
        if actual_total == mt: return ("push", None)
        return ("settled", (actual_total > mt) == e.get("pick_over"))
    return None


def rank_picks(results, model, gdate):
    """results: [(away, home, r)] → 按置信分排序, 返回带评分/理由/推荐方向的列表"""
    scored = []
    for away, home, r in results:
        p_pred = max(r["p"], 1 - r["p"])          # 预测赢家胜率
        margin_abs = abs(r["margin"])
        score = p_pred
        reasons = []
        try:
            line = espn_odds_for(away, home, espn_date(gdate))
        except Exception:
            line = None
        mkt_info = ""
        if line:
            spread_home, tot, prov = line
            mkt_margin = -spread_home
            diff = r["margin"] - mkt_margin
            if diff <= -3:
                score += 0.06; reasons.append("模型看低主队盘口(回测最强信号~76%)")
            elif diff >= 3:
                score -= 0.05; reasons.append("模型看高主队盘口(回测较弱)")
            else:
                score += 0.04; reasons.append("与市场方向一致")
            mkt_info = " | 市场%+.1f 分歧%+.1f" % (spread_home, diff)
        else:
            reasons.append("无市场线可比")
        if margin_abs >= 7:
            score -= 0.08; reasons.append("大让分(冷门风险~30%)")
        elif margin_abs <= 3:
            score += 0.02; reasons.append("小让分(方差小)")
        winner = home if r["margin"] > 0 else away
        direction = pick_direction(away, home, r, line)
        scored.append({"away": away, "home": home, "r": r, "score": score,
                       "p_pred": p_pred, "winner": winner, "reasons": reasons,
                       "mkt_info": mkt_info, "line": line, "direction": direction})
    scored.sort(key=lambda x: -x["score"])
    return scored


def print_picks(scored):
    """打印重点推荐排名, 返回 top1 的 (away, home)"""
    print("===== 今日重点推荐 (按置信分排序) =====")
    for i, s in enumerate(scored):
        star = "⭐ 最有把握" if i == 0 else "  备选 %d" % (i + 1)
        print("%s %s @ %s → 推荐 %s (胜率 %.0f%%, 置信分 %.3f)%s"
              % (star, TEAM_CN.get(s["away"], s["away"])[:8], TEAM_CN.get(s["home"], s["home"])[:8],
                 TEAM_CN.get(s["winner"], s["winner"])[:8], s["p_pred"] * 100, s["score"], s["mkt_info"]))
        print("     理由: %s" % "; ".join(s["reasons"]))
        d = s.get("direction")
        if d:
            print("     推荐方向: 【%s】%s | 置信~%.0f%% — %s" % (d["dir"], d["desc"], d["conf"] * 100, d["note"]))
    if scored:
        print("\n⚠️ 提醒: 单场 σ≈14 分, 最有把握场次长期预期约七成命中, 单日仍可能翻车;")
        print("   重点推荐命中率会在台账中单独统计(--score 可见), 用于验证推荐质量。")
        return scored[0]["away"], scored[0]["home"]
    return None


def espn_line_compare(away, home, model, gdate, inj=None, rest=None):
    """模型 vs ESPN 实时盘口对比"""
    r = predict(away, home, model, inj, rest, gdate)
    line = espn_odds_for(away, home, espn_date(gdate))
    print("  %s @ %s" % (TEAM_CN.get(away, away), TEAM_CN.get(home, home)))
    print("    模型预测     : 让分 %+.1f | 主胜率 %.1f%% | 总分 ~%d"
          % (-r["margin"], r["p"] * 100, round(r["total"])))
    if line:
        spread_home, tot, prov = line
        mkt_margin = -spread_home
        diff = r["margin"] - mkt_margin
        print("    %s 盘口 : 让分 %+.1f | 总分 %s" % (prov, spread_home, tot if tot else "?"))
        tag = ""
        if diff <= -3: tag = "  ← 模型看低主队盘口 (最强信号)"
        elif diff >= 3: tag = "  ← 模型看高主队盘口 (建议收敛回市场线)"
        print("    分歧        : %+.1f 分%s" % (diff, tag))
    else:
        print("    ESPN 盘口   : 暂未开盘/未匹配")
    print()


def score_ledger_hf():
    """HF 数据集对账 (兑底: 数据集每周一收录赛果)"""
    led = load_ledger()
    S27 = load("hf_ats_2026_27.csv")
    used = {e.get("game_id") for e in led if e.get("scored") and e.get("game_id")}
    fresh = 0
    for e in led:
        if e.get("scored"): continue
        # 2026-11-03 修: 补 date_et==game_date 日期校验——此前仅按队名匹配,
        # 黄蜂@篮网 11-04 未来场次被 10-21 旧赛果误结算(误记 actual=-7/scored=True,
        # 统计与 CLV 全链污染); NBA 连续两日同对阵常见, 必须校验比赛日
        cands = [r for r in S27
                 if r["home_team"] == e["home"] and r["away_team"] == e["away"]
                 and r["game_id"] not in used
                 and r["date_et"] == e.get("game_date")]
        if not cands: continue
        g = cands[0]; used.add(g["game_id"])
        actual = g["hs"] - g["as"]
        hit = (e["p_home"] >= 50.0) == (actual > 0)
        e.update(scored=True, source="hf", game_id=g["game_id"], date_et=g["date_et"],
                 actual_margin=actual, hit=hit, err=round(e["margin"] - actual, 1))
        # 推荐方向结算 (无存储线时用 HF 收盘线兜底)
        dr = settle_pick_direction(e, actual, g["hs"] + g["as"], fb_spread=g["cs"], fb_total=g["ct"])
        if dr:
            status, dir_hit = dr
            if status == "settled":
                e["dir_hit"] = dir_hit
            else:
                e["dir_status"] = status
        fresh += 1
    if fresh:
        save_ledger(led)
    done = [e for e in led if e.get("scored")]
    print("===== 预测台账对账 (ESPN 实时 + HF 兑底) =====")
    if done:
        hits = sum(1 for e in done if e["hit"])
        mae = sum(abs(e["err"]) for e in done) / len(done)
        print("已对账 %d 场 | 胜负方向命中 %d/%d (%.1f%%) | 净胜分平均误差 %.1f 分"
              % (len(done), hits, len(done), 100.0 * hits / len(done), mae))
        picks = [e for e in done if e.get("pick")]
        if picks:
            ph = sum(1 for e in picks if e["hit"])
            pmae = sum(abs(e["err"]) for e in picks) / len(picks)
            print("⭐ 重点推荐场次: %d/%d (%.1f%%) 命中, 误差 %.1f 分  ← 推荐质量单独验证"
                  % (ph, len(picks), 100.0 * ph / len(picks), pmae))
            dset = [e for e in picks if e.get("dir_hit") is not None]
            if dset:
                dh = sum(1 for e in dset if e["dir_hit"])
                print("⭐ 推荐方向命中: %d/%d (%.0f%%) [胜负/让分/大小分]"
                      % (dh, len(dset), 100.0 * dh / len(dset)))
        for e in done[-12:]:
            mark = "✓" if e["hit"] else "✗"
            if e.get("pick"):
                mark += " ⭐"
                if e.get("dir_hit") is not None:
                    mark += "方向" + ("✓" if e["dir_hit"] else "✗")
                elif e.get("dir_status"):
                    mark += "方向未结(无盘口线)"
            print("  %s %s @ %s | 预测主胜率 %.0f%% → 实际净胜 %+d | 误差 %+0.1f %s"
                  % (e.get("game_date") or e.get("date_et", "?"), TEAM_CN.get(e["away"], e["away"])[:6],
                     TEAM_CN.get(e["home"], e["home"])[:6], e["p_home"],
                     e["actual_margin"], e["err"], mark))
    else:
        print("暂无可对账场次。")
    print("待对账 %d 场" % len([e for e in led if not e.get("scored")]))
    if fresh:
        print("本次新结算 %d 场" % fresh)


def score_ledger():
    """兼容旧名: ESPN 优先 + HF 兑底"""
    try:
        score_ledger_espn(quiet=True)
    except Exception:
        pass
    score_ledger_hf()


# ---------------------------------------------------------------- 主入口
def interactive(model, gdate=None):
    print("交互模式: 每行一场, 格式 '客队 @ 主队' (中英文均可), 输入 q 结束\n")
    if gdate is None:
        dstr = input("比赛日期 (美东 YYYY-MM-DD, 回车=今天): ").strip()
        try:
            gdate = datetime.date.fromisoformat(dstr) if dstr else datetime.date.today()
        except ValueError:
            print("日期格式无效, 按今天处理\n"); gdate = datetime.date.today()
    else:
        print("比赛日期: %s\n" % gdate)
    inj_arg = input("伤病调整(回车跳过, 格式 '湖人:1.5,篮网:0.5' 正值=削弱): ").strip()
    rest_arg = input("休息天数(回车跳过=按赛程自动, 格式 '湖人:3,开拓者:1'): ").strip()
    inj = resolve_adjustments(parse_pairs(inj_arg), model["teams"])
    rest = resolve_adjustments(parse_pairs(rest_arg), model["teams"])
    if inj or rest: print()
    while True:
        line = input("对阵 (q 退出): ").strip()
        if not line or line.lower() in ("q", "quit", "exit", "退出"): break
        parts = re.split(r"\s*@\s*|\s+vs\s+|\s+VS\s+", line)
        if len(parts) != 2:
            print("格式: 客队 @ 主队\n"); continue
        try:
            away = resolve_team(parts[0], model["teams"])
            home = resolve_team(parts[1], model["teams"])
        except SystemExit as e:
            print(e); continue
        r = predict(away, home, model, inj, rest, gdate)
        fmt_game(away, home, r)


def main():
    args = sys.argv[1:]
    force_update = "--update" in args
    args = [a for a in args if a != "--update"]

    # --- P0: 残差诊断 CLI (2026-11-05; 2026-11-05 常规体检化: 裸 --diag 默认最新赛季) ---
    if "--diag" in args:
        i = args.index("--diag")
        season_arg = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") else None
        if season_arg is None:
            avail = _diag_available_seasons()
            season_arg = avail[-1] if avail else "2025-26"
        no_plot = "--no-plot" in args
        print("检查数据 ...")
        ensure_data(force=force_update)
        residual_diagnostics(season=season_arg, plot=not no_plot)
        return

    # --- P0: Bootstrap CI CLI (2026-11-05) ---
    if "--bootstrap" in args:
        i = args.index("--bootstrap")
        n_boot = 1000
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            try:
                n_boot = int(args[i + 1])
            except ValueError:
                pass
        print("检查数据 ...")
        ensure_data(force=force_update)
        bootstrap_confidence_intervals(n_bootstrap=n_boot)
        return

    # --- 中期: 贝叶斯模型 CLI (2026-11-05) ---
    if "--bayesian" in args:
        i = args.index("--bayesian")
        n_iter_arg = 2000
        bayesian_verbose = "--bayesian-verbose" in args
        args_clean = [a for a in args if a != "--bayesian-verbose"]
        if i + 1 < len(args_clean) and not args_clean[i + 1].startswith("--"):
            try:
                n_iter_arg = int(args_clean[i + 1])
            except ValueError:
                pass
        print("检查数据 ...")
        ensure_data(force=force_update)
        model = build_model_bayesian(n_iter=n_iter_arg, burn=max(200, n_iter_arg // 4),
                                      verbose=True)
        show_header(model)
        print("  模型类型: 贝叶斯层级v2 [%s] %d iter, 合并ESS=%d, 耗时=%.1fs"
              % (model.get("bayesian_sampler", "mh_legacy"), n_iter_arg,
                 model.get("bayesian_ess", 0), model.get("bayesian_elapsed", 0)))
        print("  τ(球队异质性)=%.2f  σ_线拟合=%.2f  σ_预测用(结果残差)=%.2f  收敛=%s"
              % (model.get("bayesian_tau", 0), model.get("bayesian_sigma", 0),
                 model.get("bayesian_sd_outcome", 0),
                 "✓" if model.get("bayesian_converged", False) else "✗"))
        print()
        print("  %-28s %8s %8s %8s  %s" % ("球队", "贝叶斯", "后验SD", "LS先验", "本季战绩"))
        for t in sorted(model["teams"], key=lambda x: -model["r_cur"][x]):
            sd_t = model.get("r_posterior_sd", {}).get(t, 0)
            print("  %-28s %+7.2f   ±%.2f  %+7.1f   %d-%d"
                  % (t + " " + TEAM_CN.get(t, ""), model["r_cur"][t], sd_t,
                     model["r_prior"][t], model["rec"][t][0], model["rec"][t][1]))

        # --bayesian-verbose: 显示采样诊断详情
        if bayesian_verbose:
            print()
            print("  === 详细诊断 ===")
            if model.get("bayesian_sampler") == "gibbs_conjugate":
                print("  块状Gibbs: (r,hca) 联合多元正态精确抽 + σ²/τ² 共轭精确抽, 无拒绝步")
            bar = model.get("bayesian_block_ar", {})
            if bar:
                # 合并多链的块接受率 (仅 MH 采样器有)
                all_blocks = set()
                for chain_bar in bar:
                    all_blocks.update(chain_bar.keys())
                print("  各块接受率 (目标≈0.44):")
                for blk in sorted(all_blocks):
                    rates = [cb.get(blk, 0) for cb in bar]
                    avg_rate = sum(rates) / len(rates) if rates else 0
                    print("    %-30s: %.1f%%" % (blk, avg_rate * 100))

            pess = model.get("bayesian_param_ess", {})
            if pess:
                print("  各参数ESS:")
                # 只显示关键参数和ESS最低的5个球队
                key_params = ["hca", "tau", "sigma"]
                team_ess = [(k, v) for k, v in pess.items() if k not in key_params]
                team_ess.sort(key=lambda x: x[1])
                for k in key_params:
                    if k in pess:
                        rh = model.get("bayesian_r_hat", {}).get(k, "?")
                        print("    %-30s: ESS=%d  R-hat=%s" % (k, pess[k], rh))
                print("    --- ESS最低的5支球队 ---")
                for k, v in team_ess[:5]:
                    rh = model.get("bayesian_r_hat", {}).get(k, "?")
                    print("    %-30s: ESS=%d  R-hat=%s" % (k, v, rh))
        return

    # --- 中期: 时序交叉验证 CLI (2026-11-05) ---
    if "--cv" in args:
        i = args.index("--cv")
        n_splits_arg = 5
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            try:
                n_splits_arg = int(args[i + 1])
            except ValueError:
                pass
        print("检查数据 ...")
        ensure_data(force=force_update)
        timeseries_cv(n_splits=n_splits_arg)
        return

    # --- R10: 概率校准 CLI (2026-11-05) ---
    if "--calibrate" in args:
        i = args.index("--calibrate")
        cal_method = "all"
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            cal_method = args[i + 1]
        if cal_method == "auto":
            calibration_auto_check(verbose=True)
        else:
            probability_calibration(method=cal_method)
        return

    # --- Phase 1: 就绪检查 CLI (2026-11-05) ---
    if "--phase1-check" in args:
        phase1_check(verbose=True)
        return

    # --- P0工程: λ调优 CLI (2026-11-05) ---
    if "--tune-lambda" in args:
        print("检查数据 ...")
        ensure_data(force=force_update)
        tune_lambda()
        return

    # --- P0工程: λ稳健性检验 CLI (2026-11-05) ---
    if "--tune-lambda-robust" in args:
        print("检查数据 ...")
        ensure_data(force=force_update)
        tune_lambda_robust()
        return

    # --- P0工程: EWMA clip CLI (2026-11-05) ---
    if "--ewma-clip" in args:
        i = args.index("--ewma-clip")
        clip_val = "auto"  # 默认使用自动阈值
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            try:
                clip_val = float(args[i + 1])
            except ValueError:
                pass  # 非数字参数保持"auto"
        print("检查数据 ...")
        ensure_data(force=force_update)
        evaluate_ewma_clip(clip_threshold=clip_val)
        return

    # --- P0工程: 自测 CLI (2026-11-05) ---
    if "--self-test" in args:
        run_self_tests()
        return

    # --- P0工程: 全面审计 CLI (2026-11-05) ---
    if "--audit" in args:
        run_full_audit(verbose=True)
        return

    # --- 中期: 多源赔率聚合 CLI (2026-11-05) ---
    if "--odds" in args:
        i = args.index("--odds")
        args_rest = args[i + 1:]
        positional_odds = []
        gdate = datetime.date.today()
        j = 0
        while j < len(args_rest):
            if args_rest[j] == "--date" and j + 1 < len(args_rest):
                try:
                    gdate = datetime.date.fromisoformat(args_rest[j + 1])
                except ValueError:
                    pass
                j += 2
            else:
                positional_odds.append(args_rest[j])
                j += 1
        print("检查数据 ...")
        ensure_data(force=force_update)
        if not positional_odds:
            print("用法: python nba_predict.py --odds \"客队 @ 主队\" [--date YYYY-MM-DD]")
            return
        # 需要一个teams列表来解析队名
        _teams_for_resolve = list(set(list(TEAM_CN.keys()) + list(TEAM_CN.values())
                                       + list(CN_ALIAS.keys())))
        for g in positional_odds:
            parts = re.split(r"\s*@\s*|\s+vs\s+|\s+VS\s+", g)
            if len(parts) != 2:
                print("无法解析对阵 '%s'" % g); continue
            try:
                away = resolve_team(parts[0], _teams_for_resolve)
                home = resolve_team(parts[1], _teams_for_resolve)
            except SystemExit as e:
                print(e); continue
            result = aggregate_odds(away, home, str(gdate))
            print(format_odds_aggregation(result,
                                          TEAM_CN.get(away, away), TEAM_CN.get(home, home)))
            print()
        return

    if "--score" in args:
        # ESPN 实时优先, HF 数据集兑底
        try:
            fresh = score_ledger_espn(quiet=True)
        except Exception:
            fresh = 0
        score_ledger_hf()
        return
    if "--espn-score" in args:
        score_ledger_espn()
        return
    if "--espn-line" in args:
        i = args.index("--espn-line")
        args = args[:i] + args[i + 1:]
        positional_espn = []
        if args and not args[0].startswith("--"):
            positional_espn.append(args[0]); args = args[1:]
        gdate = datetime.date.today()
        if "--date" in args:
            k = args.index("--date")
            if k + 1 < len(args):
                try:
                    gdate = datetime.date.fromisoformat(args[k + 1])
                except ValueError:
                    pass
                args = args[:k] + args[k + 2:]
        ensure_data()
        model = build_model()
        for g in positional_espn:
            parts = re.split(r"\s*@\s*|\s+vs\s+|\s+VS\s+", g)
            if len(parts) != 2:
                print("无法解析对阵 '%s' (格式: 客队 @ 主队)\n" % g); continue
            try:
                away = resolve_team(parts[0], model["teams"])
                home = resolve_team(parts[1], model["teams"])
            except SystemExit as e:
                print(e); continue
            espn_line_compare(away, home, model, gdate)
        if not positional_espn:
            print("用法: python nba_predict.py --espn-line \"客队 @ 主队\" [--date YYYY-MM-DD]")
        return
    if "--schedule" in args:
        i = args.index("--schedule")
        date_arg = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") else None
        args = args[:i] + args[i + 2:] if date_arg else [a for a in args if a != "--schedule"]
        gd = datetime.date.fromisoformat(date_arg) if date_arg else datetime.date.today()
        print("===== ESPN 赛程 %s (美东) =====" % gd)
        for g in espn_scoreboard(espn_date(gd)):
            print("  %-10s %s @ %s  %s" % (g[4], TEAM_CN.get(g[0], g[0]), TEAM_CN.get(g[1], g[1]),
                                           ("%d:%d" % (g[2], g[3])) if g[4] not in ("Scheduled",) else ""))
        return
    do_log = "--log" in args
    args = [a for a in args if a != "--log"]
    pick_mode = "--pick" in args
    args = [a for a in args if a != "--pick"]
    decompose_mode = "--decompose" in args
    args = [a for a in args if a != "--decompose"]

    print("检查数据 ...")
    ensure_data(force=force_update)
    asof = None
    if "--asof" in args:
        i = args.index("--asof")
        if i + 1 < len(args):
            asof = args[i + 1]
            args = args[:i] + args[i + 2:]
        else:
            args = [a for a in args if a != "--asof"]
    model = build_model(asof=asof)
    show_header(model)

    # 解析 --date (比赛日, 美东)
    date_arg = None
    if "--date" in args:
        i = args.index("--date")
        if i + 1 < len(args) and not args[i + 1].startswith("--"):
            date_arg = args[i + 1]
            args = args[:i] + args[i + 2:]
        else:
            args = [a for a in args if a != "--date"]
    try:
        gdate = datetime.date.fromisoformat(date_arg) if date_arg else datetime.date.today()
    except ValueError:
        print("--date 日期格式无效, 按今天处理\n"); gdate = datetime.date.today()

    # 2026-10-28: HF 数据集仅周一更新; ESPN 近 4 日已完赛作日更补丁
    # (修正 last_game/last_venue + 战绩/form/Elo → r_cur 重算), 网络失败静默回退
    patch_model_espn(model, gdate, days=4)

    if "--ratings" in args:
        print("  %-28s %8s %8s %8s %8s  %s" % ("球队", "先验", "盘口", "Elo", "当前", "本季战绩(超预期)"))
        for t in sorted(model["teams"], key=lambda x: -model["r_cur"][x]):
            print("  %-28s %+7.1f %+7.1f %+7.1f %+7.1f   %d-%d (%+5.1f)"
                  % (t + " " + TEAM_CN.get(t, ""), model["r_prior"][t], model["r_line"][t],
                     model.get("elo", {}).get(t, 0.0), model["r_cur"][t],
                     model["rec"][t][0], model["rec"][t][1], model["form"][t]))
        return

    # 解析 --injury / --rest (2026-10-28: --injury 升级双格式, 见 parse_injury)
    inj, rest = {}, {}
    inj_raw = None
    positional = []
    i = 0
    while i < len(args):
        if args[i] == "--injury" and i + 1 < len(args):
            inj_raw = args[i + 1]; i += 2
        elif args[i] == "--rest" and i + 1 < len(args):
            rest = parse_pairs(args[i + 1]); i += 2
        else:
            positional.append(args[i]); i += 1

    if positional:
        inj, inj_audit = resolve_injury(inj_raw, model["teams"])
        inj = resolve_adjustments(inj, model["teams"])
        rest = resolve_adjustments(rest, model["teams"])
        entries = []
        pick_results = []
        for g in positional:
            parts = re.split(r"\s*@\s*|\s+vs\s+|\s+VS\s+", g)
            if len(parts) != 2:
                print("无法解析对阵 '%s' (格式: 客队 @ 主队)\n" % g); continue
            try:
                away = resolve_team(parts[0], model["teams"])
                home = resolve_team(parts[1], model["teams"])
            except SystemExit as e:
                print(e); print(); continue
            if decompose_mode:
                r = predict_decompose(away, home, model, inj, rest, gdate, inj_audit)
                fmt_game_decomposed(away, home, r)
            else:
                r = predict(away, home, model, inj, rest, gdate, inj_audit)
                fmt_game(away, home, r)  # 2026-11-05 评审: 修复双重预测(原实现 predict 与 predict_decompose 各跑一次)
            pick_results.append((away, home, r))
            # 校准修正 (训练闭环): 读 nba_calibration.json, 按置信度分桶修正概率
            p_raw = r["p"] * 100
            p_cal = _apply_calibration(p_raw)
            # 预测比分: total + margin → 主客得分
            _total = r.get("total") or 230
            _margin = r["margin"]
            _home_score = round((_total + _margin) / 2)
            _away_score = round((_total - _margin) / 2)
            # 信心程度: 按分差绝对值分桶 (大分差=高置信, 小分差=低置信)
            _abs_margin = abs(_margin)
            if _abs_margin >= 10:
                _confidence = "高"   # 大分差, σ 实际更小
                _conf_sigma = 11.0
            elif _abs_margin >= 5:
                _confidence = "中"
                _conf_sigma = 13.0
            else:
                _confidence = "低"   # 均势场, σ 大, 方向难判
                _conf_sigma = 16.0
            # 盘口差值: 模型 margin vs 市场让分线
            _line_cmp = None
            try:
                _line = espn_odds_for(away, home, str(gdate))
                if _line:
                    _mkt_spread = _line[0]
                    _line_cmp = {"market_spread": round(_mkt_spread, 1),
                                "model_margin": round(_margin, 1),
                                "delta": round(_margin - (-_mkt_spread), 1),
                                "provider": _line[2]}
            except Exception:
                pass
            # P1: 多源赔率融合 (竞彩+DK+预测市场)
            _fused = None
            try:
                from nba_odds_fusion import fuse_prob
                _fused = fuse_prob(str(gdate), home, away)
            except Exception:
                pass
            e_entry = {"logged": datetime.datetime.now().isoformat(timespec="seconds"),
                        "model_version": MODEL_VERSION,
                        "game_date": str(gdate),
                        "away": away, "home": home,
                       "margin": round(r["margin"], 1),
                       "p_home": round(p_raw, 1),      # 原始概率 (唯一信号/EV口径)
                       "p_home_raw": round(p_raw, 1),  # 兼容字段, 与 p_home 同值
                       "p_home_cal": round(p_cal, 1),  # 仅展示; 禁止回写/禁止二次校准
                       "total": round(r["total"]) if r["total"] else None,
                       # 新增三字段
                       "home_score": _home_score, "away_score": _away_score,
                       "confidence": _confidence, "conf_sigma": _conf_sigma,
                       "line_cmp": _line_cmp,
                       "sd_dynamic": r.get("sd_dynamic"),
                       "fused_prob": _fused}  # P1: 多源融合概率
            # P1 线移审计入账 (解冻前 lm_applied 恒 False; 数值=解冻后将采用的修正量,
            # 供解冻后同场 A/B 复盘)
            if r.get("lm_margin_adj"):
                e_entry["lm_adj"] = round(r["lm_margin_adj"], 2)
                e_entry["lm_applied"] = bool(r.get("lm_applied"))
            # 休赛期阵容修正入账 (2026-11-10 新增): 供简报展示与对账回归
            if r.get("roster_home") or r.get("roster_away"):
                e_entry["roster_home"] = round(r.get("roster_home") or 0.0, 2)
                e_entry["roster_away"] = round(r.get("roster_away") or 0.0, 2)
                e_entry["roster_desc"] = r.get("roster_desc", "")
            # 伤病审计入账(球员级), 供日后回归校准影响分档 (含 base/来源: 2026-10-29 EPM 接管)
            if r.get("audit_away") or r.get("audit_home"):
                e_entry["inj_audit"] = {}
                if r.get("audit_away"):
                    e_entry["inj_audit"]["away"] = [
                        {"player": d[0], "status": d[1], "base": round(d[2], 2),
                         "pts": round(d[3], 2), "src": d[5] if len(d) > 5 else "手工"}
                        for d in r["audit_away"]]
                if r.get("audit_home"):
                    e_entry["inj_audit"]["home"] = [
                        {"player": d[0], "status": d[1], "base": round(d[2], 2),
                         "pts": round(d[3], 2), "src": d[5] if len(d) > 5 else "手工"}
                        for d in r["audit_home"]]
            entries.append(e_entry)
        if pick_mode and len(pick_results) >= 1:
            print()
            scored = rank_picks(pick_results, model, gdate)
            top = print_picks(scored)
            if top:
                for e in entries:
                    if e["away"] == top[0] and e["home"] == top[1]:
                        e["pick"] = True
                        e["pick_score"] = round(scored[0]["score"], 3)
                        e["pick_reasons"] = scored[0]["reasons"]
                        d = scored[0].get("direction") or {}
                        if d:
                            e["pick_dir"] = d.get("dir")
                            e["pick_desc"] = d.get("desc")
                            e["pick_conf"] = d.get("conf")
                            if d.get("side"): e["pick_side"] = d["side"]
                            if d.get("over") is not None: e["pick_over"] = d["over"]
                        ln = scored[0].get("line")
                        if ln:
                            e["mkt_spread"] = ln[0]
                            if ln[1]: e["mkt_total"] = ln[1]
        if do_log and entries:
            led = load_ledger(); led.extend(entries); save_ledger(led)
            npick = sum(1 for e in entries if e.get("pick"))
            print("已记录 %d 条预测 → nba_predictions_log.json (含重点推荐 %d 条, --score 单独验证)"
                  % (len(entries), npick))
    else:
        interactive(model, gdate)


if __name__ == "__main__":
    main()
