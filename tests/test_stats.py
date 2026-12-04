# -*- coding: utf-8 -*-
"""NBA 工具链 · 统计可信度测试
   检验命中率是否显著优于市场基线、置信区间宽度、过拟合检测
   纯统计计算，无网络依赖

   运行: python tests\\test_stats.py
"""
import os, sys, math

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PASS, FAIL = [], []


def chk(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    if detail:
        print(f"  {'✓' if cond else '✗'} {name} — {detail}")


# ================================ 1. 正态 CDF (用于 z 检验) ================================
def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# ================================ 2. 单比例 z 检验 ================================
def proportion_ztest(hits, total, baseline=0.5):
    """H0: p = baseline vs H1: p != baseline (双侧)
    返回 (z, p_value, hit_rate)"""
    if total < 30:
        return None, None, hits / total if total else 0.0
    p_hat = hits / total
    se = math.sqrt(baseline * (1 - baseline) / total)
    if se == 0:
        return 0.0, 1.0, p_hat
    z = (p_hat - baseline) / se
    p_value = 2 * (1 - norm_cdf(abs(z)))
    return z, p_value, p_hat


# ================================ 3. Wilson 置信区间 ================================
def wilson_ci(hits, total, confidence=0.95):
    """Wilson score interval — 小样本比正态近似更可靠"""
    if total == 0:
        return (0.0, 0.0)
    p_hat = hits / total
    z = 1.96 if confidence == 0.95 else 2.576 if confidence == 0.99 else 1.645
    denom = 1 + z**2 / total
    center = (p_hat + z**2 / (2 * total)) / denom
    half = z * math.sqrt(p_hat * (1 - p_hat) / total + z**2 / (4 * total**2)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


# ================================ 4. 过拟合检测 ================================
def overfitting_check(train_hits, train_n, test_hits, test_n):
    """训练 vs 测试性能差；差 > 10pp 预警"""
    if train_n == 0 or test_n == 0:
        return None
    train_rate = train_hits / train_n
    test_rate = test_hits / test_n
    gap = train_rate - test_rate
    return {"train_rate": train_rate, "test_rate": test_rate, "gap": gap,
            "warning": gap > 0.10}


# ================================ 5. Brier Score & Log Loss ================================
def brier_score(probs, actuals):
    """均方误差，越低越好 (0 = 完美)"""
    return sum((p - a)**2 for p, a in zip(probs, actuals)) / len(probs)


def log_loss(probs, actuals, eps=1e-15):
    """对错误预测惩罚更重"""
    return -sum(a * math.log(p + eps) + (1 - a) * math.log(1 - p + eps)
                 for p, a in zip(probs, actuals)) / len(probs)


# ================================ 测试用例 ================================
print("=" * 60)
print("统计可信度测试")
print("=" * 60)

# ---- 43 场 76.7% (模型文档声称) ----
z, p_val, rate = proportion_ztest(33, 43, 0.5)
chk("43场76.7%→z显著", z is not None and abs(z) > 1.96,
    f"z={z:.2f}, p={p_val:.4f}")
ci = wilson_ci(33, 43)
chk("43场76.7%→CI宽度", ci[1] - ci[0] < 0.30,
    f"95% CI = [{ci[0]:.1%}, {ci[1]:.1%}], 宽 {ci[1]-ci[0]:.1%}")

# ---- 40 场 68% (当前实盘) ----
z, p_val, rate = proportion_ztest(27, 40, 0.5)
chk("40场68%→z显著", z is not None and abs(z) > 1.96,
    f"z={z:.2f}, p={p_val:.4f}")
ci = wilson_ci(27, 40)
chk("40场68%→CI宽度", ci[1] - ci[0] < 0.30,
    f"95% CI = [{ci[0]:.1%}, {ci[1]:.1%}]")

# ---- 样本量不足警告 ----
z, p_val, rate = proportion_ztest(5, 10, 0.5)
chk("10场→样本不足", z is None,
    "n<30 不做统计推断")

# ---- 边界情况 ----
z, p_val, rate = proportion_ztest(0, 30, 0.5)
chk("0/30→z显著负", z is not None and z < -1.96,
    f"z={z:.2f}")
z, p_val, rate = proportion_ztest(30, 30, 0.5)
chk("30/30→z显著正", z is not None and z > 1.96,
    f"z={z:.2f}")

# ---- 过拟合检测 ----
chk("训练76.7% vs 测试65%→过拟合",
    overfitting_check(33, 43, 13, 20)["warning"] is True,
    f"gap={overfitting_check(33, 43, 13, 20)['gap']:.1%}")
chk("训练68% vs 测试66%→无过拟合",
    overfitting_check(27, 40, 13, 20)["warning"] is False,
    f"gap={overfitting_check(27, 40, 13, 20)['gap']:.1%}")

# ---- Brier Score ----
probs = [0.65, 0.40, 0.80, 0.30]
actuals = [1, 0, 1, 0]
bs = brier_score(probs, actuals)
chk("Brier: 完美预测=0", brier_score([1.0, 0.0], [1, 0]) == 0.0)
chk("Brier: 实际值合理", 0.0 <= bs <= 0.5,
    f"Brier={bs:.3f}")

# ---- Log Loss ----
ll = log_loss(probs, actuals)
chk("LogLoss: 完美=0", log_loss([1.0, 0.0], [1, 0]) < 1e-6)
chk("LogLoss: 实际值合理", 0.0 <= ll < 1.0,
    f"LogLoss={ll:.3f}")
# 极端自信错误应被重罚
ll_bad = log_loss([0.99, 0.99], [0, 0])
chk("LogLoss: 极端自信错误重罚", ll_bad > 4.0,
    f"LogLoss={ll_bad:.2f}")

# ================================ 汇总 ================================
print(f"\n{'=' * 60}")
print(f"统计可信度测试: {len(PASS)} 通过, {len(FAIL)} 失败 / 共 {len(PASS) + len(FAIL)} 项")
if FAIL:
    print("失败项:")
    for n in FAIL:
        print(f"  ✗ {n}")
    sys.exit(1)
print("全部通过 ✓")
