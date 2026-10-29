@echo off
chcp 65001 > nul
title BPA700 自动化打包工具
echo ===================================================
echo        BPA700 自动化构建与打包系统
echo ===================================================
echo.

:: 检查 Python 环境
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python。
    pause
    exit /b
)

:: 执行打包脚本
python build.py

echo.
echo 按任意键退出...
pause > nul