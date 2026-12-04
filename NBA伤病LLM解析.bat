@echo off
chcp 65001 >nul
title NBA伤病LLM解析 (硅基流动免费模型)
cd /d "%~dp0"
echo ==============================================================
echo   伤病新闻 → --injury 参数串
echo   用法: 先复制伤病新闻文本到剪贴板, 再运行本脚本
echo   结果自动回写剪贴板, 可直接粘贴使用
echo ==============================================================
python nba_injury_llm.py --clip --copy
echo.
pause
