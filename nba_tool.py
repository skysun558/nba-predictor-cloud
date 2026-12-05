# -*- coding: utf-8 -*-
"""nba_tool.py — 轻量 CLI 分发器 (替代缺失的 nba_tool.pyz)

子命令:
  predict   -> nba_predict.py
  report    -> nba_daily_report.py
  gate      -> nba_value_gate.py
  alert     -> nba_injury_alert.py
  epm       -> nba_epm_fetch.py
  calib     -> nba_calibrate.py
  backtest  -> nba_daily_report.py --backtest
  eval      -> nba_eval.py (作为脚本运行时不需要)
"""
from __future__ import annotations

import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
MAP = {
    "predict": "nba_predict.py",
    "report": "nba_daily_report.py",
    "gate": "nba_value_gate.py",
    "alert": "nba_injury_alert.py",
    "epm": "nba_epm_fetch.py",
    "calib": "nba_calibrate.py",
}


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    sub = args[0]
    if sub == "backtest":
        cmd = [sys.executable, os.path.join(BASE, "nba_daily_report.py"), "--backtest"] + args[1:]
    elif sub in MAP:
        cmd = [sys.executable, os.path.join(BASE, MAP[sub])] + args[1:]
    else:
        # 裸参数转发给 predict
        cmd = [sys.executable, os.path.join(BASE, "nba_predict.py")] + args
    return subprocess.call(cmd, cwd=BASE)


if __name__ == "__main__":
    raise SystemExit(main())
