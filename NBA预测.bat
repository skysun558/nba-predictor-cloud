@echo off
chcp 65001 >nul
cd /d "%~dp0"
python nba_predict.py %*
echo.
pause
