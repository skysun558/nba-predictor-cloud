@echo off
chcp 65001 >nul
cd /d "%~dp0"
python nba_value_gate.py %*
echo.
pause
