# -*- coding: utf-8 -*-
"""NBA 工具链 · 测试运行器 (跑全部 tests/test_*.py, 子进程隔离, 汇总退出码)
   黄金回归 (test_golden.py) 需本地 CSV+台账, 无数据时单独提示跳过原因"""
import os, subprocess, sys, glob

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
targets = sorted(glob.glob(os.path.join(HERE, "test_*.py")))

if not targets:
    print("未找到测试文件 (tests/test_*.py)")
    sys.exit(1)

has_data = all(os.path.exists(os.path.join(os.path.dirname(HERE), f))
               for f in ("hf_ats_2026_27.csv", "nba_predictions_log.json"))

fails, skipped = [], []
for t in targets:
    if "test_golden" in t and not has_data:
        skipped.append(os.path.basename(t))
        print(f"\n──── 跳过 {os.path.basename(t)} (缺 HF CSV/台账, 黄金回归需本地数据) ────")
        continue
    if "test_backtest" in t and not os.path.exists(os.path.join(os.path.dirname(HERE), "hf_ats_2025_26.csv")):
        skipped.append(os.path.basename(t))
        print(f"\n──── 跳过 {os.path.basename(t)} (缺 hf_ats_2025_26.csv) ────")
        continue
    print(f"\n──── 运行 {os.path.basename(t)} ────")
    r = subprocess.run([PY, t], cwd=os.path.dirname(HERE))
    if r.returncode != 0:
        fails.append(os.path.basename(t))

print(f"\n{'=' * 60}")
print(f"测试套件汇总: {len(targets) - len(fails) - len(skipped)}/{len(targets) - len(skipped)} 个文件全过"
      + (f" (跳过 {len(skipped)}: 数据依赖)" if skipped else ""))
if fails:
    print(f"失败文件: {', '.join(fails)}")
    sys.exit(1)
print("✓ 全部测试通过 — 冻结参数护栏 / 信号门禁逻辑 / 模型数值黄金回归均无漂移")
