@echo off
chcp 65001 >nul
cd /d %~dp0
echo ============================================
echo  竞彩赔率快照 + ⭐重点串100元收益追踪
echo ============================================
python nba_jc_track.py
echo.
pause
