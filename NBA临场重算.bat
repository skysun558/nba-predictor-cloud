@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 临场终重算: 用最新伤停重跑当日预测并刷新简报
echo 用法: 双击前请先改下面的日期和伤停串
echo 日期(美东) :
set /p D=
echo 伤停串(留空=用台账原口径):
set /p I=
if "%I%"=="" (python nba_live_refresh.py --date %D% --force) else (python nba_live_refresh.py --date %D% --injury "%I%" --force)
echo.
pause