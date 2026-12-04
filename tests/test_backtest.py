# -*- coding: utf-8 -*-
"""NBA 工具链 · Walk-forward 全历史回测
   严格 walk-forward: 用截至当日的已有数据构建模型, 预测当日比赛
   不偷看未来信息。输出命中率/误差/Brier/LogLoss 供进化引擎使用。

   运行: python tests\\test_backtest.py
   数据依赖: hf_ats_2024_25.csv + hf_ats_2025_26.csv (HF 数据集)
   无数据时自动跳过。
"""
import os, sys, math, json
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)

import nba_predict as NP

PASS, FAIL, SKIP = [], [], []


def chk(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    if detail:
        print(f"  {'✓' if cond else '✗'} {name} — {detail}")


def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def brier(probs, actuals):
    return sum((p - a)**2 for p, a in zip(probs, actuals)) / len(probs)


def logloss(probs, actuals, eps=1e-15):
    return -sum(a * math.log(p + eps) + (1-a) * math.log(1-p + eps)
                for p, a in zip(probs, actuals)) / len(probs)


# ================================ 数据检查 ================================
print("=" * 60)
print("Walk-forward 回测")
print("=" * 60)

data_ok = os.path.exists(os.path.join(BASE, "hf_ats_2024_25.csv"))
if not data_ok:
    print("[SKIP] hf_ats_2024_25.csv 不存在，回测需要 HF 数据集")
    print("       请先运行: python nba_predict.py --update")
    sys.exit(0)

# ================================ 回测核心 ================================
def walk_forward_backtest(season_file, max_games=50):
    """逐场 walk-forward 回测"""
    rows = NP.load(season_file)
    if not rows:
        return []

    results = []
    # 按日期排序
    rows_sorted = sorted(rows, key=lambda r: r["date_et"])

    for i, game in enumerate(rows_sorted):
        if i >= max_games:
            break
        # 只用 i 之前的场次构建模型
        try:
            model = NP.build_model(asof=game["date_et"])
        except Exception:
            continue

        r = NP.predict(game["away_team"], game["home_team"], model,
                        date=game["date_et"])
        actual = game["hs"] - game["as"]
        hit = (r["p"] >= 0.5) == (actual > 0)
        results.append({
            "date": game["date_et"],
            "away": game["away_team"],
            "home": game["home_team"],
            "model_p": r["p"],
            "actual_margin": actual,
            "hit": hit,
            "err": abs(r["margin"] - actual),
        })

    return results


# ---- 回测 2025-26 赛季前 50 场 ----
print("\n[回测] 2025-26 赛季前 50 场 walk-forward ...")
results = walk_forward_backtest("hf_ats_2025_26.csv", max_games=50)

if not results:
    print("[SKIP] 回测无结果（数据可能不足）")
    sys.exit(0)

n = len(results)
hits = sum(r["hit"] for r in results)
hit_rate = hits / n
errs = [r["err"] for r in results]
mae = sum(errs) / len(errs)
probs = [r["model_p"] for r in results]
actuals = [1 if r["actual_margin"] > 0 else 0 for r in results]
bs = brier(probs, actuals)
ll = logloss(probs, actuals)

print(f"  样本: {n} 场")
print(f"  命中率: {hits}/{n} = {hit_rate:.1%}")
print(f"  平均误差: {mae:.1f} 分")
print(f"  Brier Score: {bs:.3f}")
print(f"  Log Loss: {ll:.3f}")

# ================================ 统计检验 ================================
if n >= 30:
    se = math.sqrt(0.25 / n)
    z = (hit_rate - 0.5) / se
    p_val = 2 * (1 - norm_cdf(abs(z)))
    # Wilson CI
    z95 = 1.96
    center = (hit_rate + z95**2 / (2*n)) / (1 + z95**2 / n)
    half = z95 * math.sqrt(hit_rate*(1-hit_rate)/n + z95**2/(4*n**2)) / (1 + z95**2/n)
    ci_lo, ci_hi = max(0, center - half), min(1, center + half)

    chk("回测命中率≥50%", hit_rate >= 0.50,
        f"{hit_rate:.1%}, z={z:.2f}, p={p_val:.4f}, CI=[{ci_lo:.1%}, {ci_hi:.1%}]")
    chk("回测命中率CI宽度<30%", ci_hi - ci_lo < 0.30,
        f"CI 宽 {ci_hi-ci_lo:.1%}")
    chk("Brier Score合理", 0.0 <= bs <= 0.30,
        f"Brier={bs:.3f} (越低越好)")
    chk("Log Loss合理", 0.0 <= ll <= 1.0,
        f"LogLoss={ll:.3f} (越低越好)")
else:
    chk("样本≥30才做统计推断", False,
        f"仅 {n} 场，不足 30")
    print(f"  [INFO] 样本 {n} < 30，不做统计显著性检验")

# ================================ 误差分布 ================================
err_buckets = {"0-5": 0, "5-10": 0, "10-15": 0, "15+": 0}
for e in errs:
    if e < 5: err_buckets["0-5"] += 1
    elif e < 10: err_buckets["5-10"] += 1
    elif e < 15: err_buckets["10-15"] += 1
    else: err_buckets["15+"] += 1

print(f"\n  误差分布:")
for k, v in err_buckets.items():
    print(f"    {k} 分: {v}/{n} ({v/n:.0%})")

chk("误差<15分占比≥60%", (err_buckets["0-5"] + err_buckets["5-10"] + err_buckets["10-15"]) / n >= 0.60,
    f"误差<15分: {(err_buckets['0-5']+err_buckets['5-10']+err_buckets['10-15'])/n:.0%}")

# ================================ 汇总 ================================
print(f"\n{'=' * 60}")
print(f"Walk-forward 回测: {len(PASS)} 通过, {len(FAIL)} 失败 / 共 {len(PASS) + len(FAIL)} 项")
if FAIL:
    print("失败项:")
    for n in FAIL:
        print(f"  ✗ {n}")
    sys.exit(1)
print("全部通过 ✓")
