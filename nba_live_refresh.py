# -*- coding: utf-8 -*-
"""
nba_live_refresh.py — 临场终重算（用最新名单 + 最新竞彩/DK 线重跑当日预测并入账）
========================================================
背景: 14:00 初版 / 21:00 终版的模型口径是早盘伤停+早盘线; 临场前(伤停最终更新
ET 13:30/17:00 后、竞彩停售前)伤停与线都会变。本脚本用最新 --injury 重算当日
场次并覆盖更新台账, 供"临场最终口径"下注参考。

过程(与 2026-11-04 手工复核一致, 安全封装):
  1. 校验目标美东日台账有当日条目、且存在未结算条目(已结算绝不改)
  2. 备份台账 → .temp/backup_ledger_<时间戳>.json (可随时回滚)
  3. 移除当日【未结算】旧条目
  4. 调 nba_daily_report.py --predict --date <日> --injury <最新伤停> 重新入账+出简报
  5. 提示已更新

用法: python nba_live_refresh.py --date 2026-11-04 --injury "队=球员:状态,..."
冻结合规: 同一模型、同一参数, 仅换更晚的输入(伤停/线), 不改任何系数。
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import nba_daily_report as R


def main():
    ap = argparse.ArgumentParser(description="临场终重算: 最新伤停/线 重跑当日预测入账")
    ap.add_argument("--date", required=True, help="美东比赛日 YYYY-MM-DD")
    ap.add_argument("--injury", default="", help="最新伤停串(球员级, 与 --predict 同格式)")
    ap.add_argument("--force", action="store_true", help="跳过交互确认(定时任务用)")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    try:
        d = datetime.date.fromisoformat(a.date)
    except ValueError:
        print(f"[liver] 日期无效: {a.date}")
        return 1

    ledger = R.load_json(R.LEDGER, [])
    day = [e for e in ledger if (e.get("game_date") or "")[:10] == a.date]
    if not day:
        print(f"[liver] {a.date} 台账无条目, 无法重算(请先跑 --predict)。")
        return 1
    unsettled = [e for e in day if not e.get("scored")]
    if not unsettled:
        print(f"[liver] {a.date} 条目已全部结算(比赛已结束), 无需重算。")
        return 1

    if not a.force:
        ans = input(f"[liver] {a.date} 有 {len(day)} 条, 未结算 {len(unsettled)} 条将被移除重入"
                    f"(备份可回滚)。继续? [y/N] ").strip().lower()
        if ans != "y":
            print("[liver] 已取消。")
            return 0

    # 1) 备份
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(R.BASE, ".temp", f"backup_ledger_{ts}.json")
    os.makedirs(os.path.dirname(bak), exist_ok=True)
    shutil.copy2(R.LEDGER, bak)
    print(f"[liver] 台账备份 → {bak}")

    # 2) 移除当日未结算
    keep = [e for e in ledger if (e.get("game_date") or "")[:10] != a.date or e.get("scored")]
    R.save_json(R.LEDGER, keep)
    print(f"[liver] 已移除 {len(unsettled)} 条未结算旧条目, 台账剩 {len(keep)} 条")

    # 3) 重预测入账+出简报
    cmd = [sys.executable, "nba_daily_report.py", "--predict", "--date", a.date]
    if a.injury:
        cmd += ["--injury", a.injury]
    print(f"[liver] 运行: {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=BASE)
    if r.returncode != 0:
        print("[liver] ⚠ 重预测退出码非 0, 请检查输出; 台账已备份可回滚。")
        return r.returncode

    # 4) 校验
    led2 = R.load_json(R.LEDGER, [])
    n2 = sum(1 for e in led2 if (e.get("game_date") or "")[:10] == a.date)
    print(f"[liver] ✅ 完成: {a.date} 现 {n2} 条新口径(最新伤停/线), 简报已刷新。"
          f" 下注前建议再跑 NBA线位监控.bat + NBA价值门禁.bat。")
    return 0


if __name__ == "__main__":
    sys.exit(main())