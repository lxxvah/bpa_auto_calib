@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title BPA700 自动推送

set "REPO_URL=https://github.com/lxxvah/bpa_auto_calib.git"
set "BRANCH=main"
set "DRY=0"
set "SUBJECT="
set "PROXY="

:parse_args
if "%~1"=="" goto :args_done
if /i "%~1"=="--dry" (
    set "DRY=1"
    shift
    goto :parse_args
)
if /i "%~1"=="-url" (
    set "REPO_URL=%~2"
    shift
    shift
    goto :parse_args
)
if /i "%~1"=="-proxy" (
    set "PROXY=%~2"
    shift
    shift
    goto :parse_args
)
if /i "%~1"=="-b" (
    set "BRANCH=%~2"
    shift
    shift
    goto :parse_args
)
set "SUBJECT=%~1"
shift
goto :parse_args

:args_done
echo ===================================================
echo        BPA700 自动推送工具（预检 + 提交 + 推送）
echo ===================================================
echo   仓库：%REPO_URL%
echo   分支：%BRANCH%
echo   用法：push.bat                       自动识别改动并生成更新点
echo         push.bat "提交说明"             使用自定义标题
echo         push.bat --dry                  只预览更新点，不提交不推送
echo         push.bat -url ^<地址^>           临时更换远程仓库地址
echo         push.bat -proxy ^<代理^>         临时使用代理（如 http://127.0.0.1:7890）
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
) else (
    set "CUR_URL="
    for /f "delims=" %%r in ('git remote get-url origin') do set "CUR_URL=%%r"
    if /i not "!CUR_URL!"=="%REPO_URL%" (
        git remote set-url origin %REPO_URL%
        echo [信息] 远程地址已更新为 %REPO_URL%
    )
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

if defined PROXY (
    set "HTTP_PROXY=%PROXY%"
    set "HTTPS_PROXY=%PROXY%"
    set "ALL_PROXY=%PROXY%"
    echo [信息] 本次使用代理：%PROXY%
) else (
    for /f "delims=" %%p in ('git config --get http.proxy 2^>nul') do set "PROXY_CFG=%%p"
    if defined PROXY_CFG echo [信息] 检测到 Git 代理配置：!PROXY_CFG!
)

echo [1/4] 预检远程仓库...
set "LS_OUT=%TEMP%\bpa_ls_remote_%RANDOM%.txt"
git ls-remote --heads %REPO_URL% >"%LS_OUT%" 2>&1
if errorlevel 1 goto :precheck_failed
del /q "%LS_OUT%" >nul 2>&1

echo [2/4] 扫描改动...
git add -A
if errorlevel 1 (
    echo [错误] 暂存失败：常见原因是目录中存在非法文件名（例如名为 nul 的文件）。
    goto :fail
)

set "HAS_CHANGE=0"
git diff --cached --quiet
if errorlevel 1 set "HAS_CHANGE=1"

if "%HAS_CHANGE%"=="0" (
    echo       没有新的文件改动，跳过提交，直接推送已有提交。
) else (
    set "COUNT=0"
    for /f "delims=" %%f in ('git diff --cached --name-only') do set /a COUNT+=1
    echo       检测到 !COUNT! 个文件有变化。

    echo [3/4] 生成更新点并提交...
    set "MSG_FILE=%TEMP%\bpa_commit_msg_%RANDOM%.txt"
    if "%SUBJECT%"=="" (
        powershell -NoProfile -ExecutionPolicy Bypass -File "tools\make_commit_msg.ps1" -Out "!MSG_FILE!" >nul
    ) else (
        powershell -NoProfile -ExecutionPolicy Bypass -File "tools\make_commit_msg.ps1" -Out "!MSG_FILE!" -Subject "%SUBJECT%" >nul
    )
    if not exist "!MSG_FILE!" (
        echo [错误] 更新点生成失败，请检查 tools\make_commit_msg.ps1。
        goto :fail
    )
    echo ---------------- 本次提交内容 ----------------
    chcp 65001 >nul
    type "!MSG_FILE!"
    chcp 936 >nul
    echo ----------------------------------------------

    if "%DRY%"=="1" (
        echo [试运行] 远程预检通过，已暂存 !COUNT! 个文件，未提交、未推送。
        echo          如需撤销暂存：git reset
        goto :cleanup
    )

    git commit -F "!MSG_FILE!" -q
    if errorlevel 1 (
        echo [错误] 提交失败，请查看上方 Git 输出。
        goto :fail
    )
)

if "%DRY%"=="1" (
    echo [试运行] 远程预检通过，未提交、未推送。
    goto :cleanup
)

git rev-parse --verify HEAD >nul 2>&1
if errorlevel 1 (
    echo [错误] 本地还没有任何提交，无法推送。
    goto :fail
)

echo [4/4] 推送到 origin/%BRANCH% ...
set "PUSH_OUT=%TEMP%\bpa_push_%RANDOM%.txt"
git push -u origin %BRANCH% >"%PUSH_OUT%" 2>&1
set "PUSH_RC=%errorlevel%"
chcp 65001 >nul
type "%PUSH_OUT%"
chcp 936 >nul
if "%PUSH_RC%"=="0" goto :pushed

findstr /i /c:"non-fast-forward" /c:"rejected" /c:"fetch first" "%PUSH_OUT%" >nul 2>&1
if errorlevel 1 goto :push_failed

echo [提示] 远程有新提交，先同步再推送...
del /q "%PUSH_OUT%" >nul 2>&1
git pull --rebase origin %BRANCH%
if errorlevel 1 (
    echo [错误] 同步远程失败：请先手动解决冲突后再执行 push.bat。
    goto :fail
)
git push -u origin %BRANCH%
if errorlevel 1 goto :push_failed

:pushed
del /q "%PUSH_OUT%" >nul 2>&1
set "HASH="
for /f "delims=" %%h in ('git rev-parse --short HEAD') do set "HASH=%%h"
echo.
echo [完成] 已推送到 %BRANCH%，提交 !HASH!
goto :cleanup

:precheck_failed
echo       远程预检未通过，返回信息：
chcp 65001 >nul
type "%LS_OUT%"
chcp 936 >nul
del /q "%LS_OUT%" >nul 2>&1
echo.
echo [提示] 若提示 Repository not found：
echo        - 公开仓库出现该提示，通常是用户名/仓库名与实际不一致，
echo          请到 GitHub 仓库页复制 HTTPS 地址后执行：push.bat -url ^<地址^>
echo        - 私有仓库未登录时也会返回该提示，需先配置凭据（PAT 或 Git Credential Manager）
echo [提示] 若提示 Could not connect / timed out：
echo        - 网络无法直连 GitHub，请用代理：push.bat -proxy http://127.0.0.1:7890
echo        - 或一次性配置：git config --global http.proxy http://127.0.0.1:7890
goto :fail

:push_failed
echo [错误] 推送失败，请查看上方 Git 返回信息。
echo        - Repository not found：仓库地址不对或私有仓库未登录
echo        - Could not connect / timed out：网络或代理问题，可用 push.bat -proxy ^<代理^>
del /q "%PUSH_OUT%" >nul 2>&1
goto :fail

:cleanup
if defined MSG_FILE if exist "!MSG_FILE!" del /q "!MSG_FILE!" >nul 2>&1
echo.
pause
exit /b 0

:fail
if defined MSG_FILE if exist "!MSG_FILE!" del /q "!MSG_FILE!" >nul 2>&1
echo.
pause
exit /b 1

:done
echo.
pause
exit /b 0
