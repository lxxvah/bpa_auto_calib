@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title BPA700 自动推送

set "REPO_URL=https://github.com/1xxvah/bpa_auto_calib.git"
set "BRANCH=main"

set "DRY=0"
set "SUBJECT=%~1"
if /i "%~1"=="--dry" (
    set "DRY=1"
    set "SUBJECT="
)

echo ===================================================
echo        BPA700 自动推送工具（提交 + 推送 main）
echo ===================================================
echo   仓库：%REPO_URL%
echo   用法：push.bat            自动识别改动并生成更新点
echo         push.bat "提交说明"  使用自定义标题
echo         push.bat --dry       只预览更新点，不提交不推送
echo.

where git >nul 2>&1
if errorlevel 1 (
    echo [错误] 未检测到 Git，请先安装 Git for Windows 并加入 PATH。
    goto :fail
)

if not exist ".git" (
    echo [信息] 当前目录不是 Git 仓库，正在初始化...
    git init >nul
)

git remote get-url origin >nul 2>&1
if errorlevel 1 (
    git remote add origin %REPO_URL%
    echo [信息] 已关联远程仓库 origin。
)

set "CURBR="
for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD 2^>nul') do set "CURBR=%%b"
if /i not "!CURBR!"=="%BRANCH%" (
    git branch -M %BRANCH%
    echo [信息] 当前分支已切换为 %BRANCH%。
)

git config user.name >nul 2>&1
if errorlevel 1 (
    git config user.name "bpa_auto_calib"
    echo [提示] 未配置 Git 用户名，已使用本地默认值 bpa_auto_calib。
)
git config user.email >nul 2>&1
if errorlevel 1 (
    git config user.email "bpa_auto_calib@local"
    echo [提示] 未配置 Git 邮箱，已使用本地默认值 bpa_auto_calib@local。
)

echo [1/4] 扫描改动...
git add -A
if errorlevel 1 (
    echo [错误] 暂存失败：常见原因是目录中存在非法文件名（例如名为 nul 的文件）。
    goto :fail
)
git diff --cached --quiet
if not errorlevel 1 (
    echo [信息] 没有检测到任何改动，无需提交。
    goto :done
)

set "COUNT=0"
for /f "delims=" %%f in ('git diff --cached --name-only') do set /a COUNT+=1
echo       检测到 !COUNT! 个文件有变化。

echo [2/4] 生成更新点...
set "MSG_FILE=%TEMP%\bpa_commit_msg_%RANDOM%.txt"
if "%SUBJECT%"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "tools\make_commit_msg.ps1" -Out "%MSG_FILE%" >nul
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "tools\make_commit_msg.ps1" -Out "%MSG_FILE%" -Subject "%SUBJECT%" >nul
)
if not exist "%MSG_FILE%" (
    echo [错误] 更新点生成失败，请检查 tools\make_commit_msg.ps1。
    goto :fail
)
echo ---------------- 本次提交内容 ----------------
chcp 65001 >nul
type "%MSG_FILE%"
chcp 936 >nul
echo ----------------------------------------------

if "%DRY%"=="1" (
    echo [试运行] 已暂存 !COUNT! 个文件，未提交、未推送。
    echo          如需撤销暂存：git reset
    goto :cleanup
)

echo [3/4] 提交...
git commit -F "%MSG_FILE%" -q
if errorlevel 1 (
    echo [错误] 提交失败，请查看上方 Git 输出。
    goto :fail
)

echo [4/4] 推送到 origin/%BRANCH% ...
git push -u origin %BRANCH%
if errorlevel 1 (
    echo [提示] 直接推送失败，尝试先同步远程再推送...
    git pull --rebase origin %BRANCH%
    if errorlevel 1 (
        echo [错误] 同步远程失败：请检查网络，或确认 GitHub 登录凭据是否有效。
        goto :fail
    )
    git push -u origin %BRANCH%
    if errorlevel 1 (
        echo [错误] 推送失败：请检查网络与仓库写权限。
        goto :fail
    )
)

set "HASH="
for /f "delims=" %%h in ('git rev-parse --short HEAD') do set "HASH=%%h"
echo.
echo [完成] 已推送到 %BRANCH%，提交 !HASH!
goto :cleanup

:cleanup
if defined MSG_FILE if exist "%MSG_FILE%" del /q "%MSG_FILE%" >nul 2>&1
echo.
pause
exit /b 0

:fail
if defined MSG_FILE if exist "%MSG_FILE%" del /q "%MSG_FILE%" >nul 2>&1
echo.
pause
exit /b 1

:done
echo.
pause
exit /b 0
