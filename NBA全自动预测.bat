@echo off
chcp 65001 >nul
title NBA 全自动预测链（对账→EPM→伤病拼串→预测→简报→时长采集）
cd /d "%~dp0"
echo ================================================================
echo  NBA 全自动预测链  NBA项目\nba_daily_report.py --autopredict
echo  流程: 对账+进化 → EPM刷新 → ESPN伤病自动拼串 → 预测入账+简报
echo        → 病伤缺席时长采集  (明日美东比赛日)
echo  说明: 每步失败自动降级继续并写进简报注记, 不中断
echo ================================================================
python nba_daily_report.py --autopredict
echo.
echo 运行结束。简报文件: nba_report_日期.md  (按任意键关闭)
pause >nul
