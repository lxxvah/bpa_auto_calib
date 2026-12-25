@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title BPA700 自动推送

set "REPO_URL=https://github.com/lxxvah/bpa_auto_calib.git"
set "REPO_URL2=https://gitee.com/lxxvah/bpa_auto_calib.git"
set "BRANCH=main"
set "DRY=0"
set "SUBJECT="
set "PROXY="
set "SKIP2=0"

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
if /i "%~1"=="-url2" (
    set "REPO_URL2=%~2"
    shift
    shift
    goto :parse_args
)
if /i "%~1"=="-nogitee" (
    set "SKIP2=1"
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
echo        BPA700 自动推送工具（双仓库：GitHub + Gitee）
echo ===================================================
echo   GitHub：%REPO_URL%
echo   Gitee ：%REPO_URL2%
echo   分支　：%BRANCH%
echo   用法　：push.bat                       自动识别改动并生成更新点
echo           push.bat "提交说明"             使用自定义标题
echo           push.bat --dry                  只预览更新点，不提交不推送
echo           push.bat -url ^<地址^>           临时更换 GitHub 仓库地址
echo           push.bat -url2 ^<地址^>          临时更换 Gitee 仓库地址
echo           push.bat -proxy ^<代理^>         临时使用代理（如 http://127.0.0.1:7890）
echo           push.bat -nogitee                只推 GitHub，跳过 Gitee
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

call :ensure_remote origin %REPO_URL%
call :ensure_remote gitee %REPO_URL2%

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
set "LS1=%TEMP%\bpa_ls1_%RANDOM%.txt"
set "LS2=%TEMP%\bpa_ls2_%RANDOM%.txt"
set "OK1=1"
set "OK2=1"
git ls-remote --heads %REPO_URL% >"%LS1%" 2>&1
if errorlevel 1 set "OK1=0"
git ls-remote --heads %REPO_URL2% >"%LS2%" 2>&1
if errorlevel 1 set "OK2=0"
if "%SKIP2%"=="1" (
    set "OK2=0"
    echo       [跳过] 指定了 -nogitee，不推送 Gitee。
)
if "%OK1%"=="0" (
    echo       GitHub 预检未通过：
    chcp 65001 >nul
    type "%LS1%"
    chcp 936 >nul
)
if "%OK2%"=="0" if not "%SKIP2%"=="1" (
    echo       Gitee 预检未通过：
    chcp 65001 >nul
    type "%LS2%"
    chcp 936 >nul
)
del /q "%LS1%" >nul 2>&1
del /q "%LS2%" >nul 2>&1
if "%OK1%%OK2%"=="00" goto :precheck_failed
if "%OK1%"=="1" echo       GitHub 连接正常。
if "%OK2%"=="1" echo       Gitee 连接正常。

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

echo [4/4] 开始推送...
set "PUSHED=0"
set "FAILED=0"
if "%OK1%"=="1" (
    call :push_one origin GitHub
    if errorlevel 1 (set "FAILED=1") else (set /a PUSHED+=1)
) else (
    echo       [跳过] GitHub 预检未通过。
    set "FAILED=1"
)
if "%OK2%"=="1" (
    call :push_one gitee Gitee
    if errorlevel 1 (set "FAILED=1") else (set /a PUSHED+=1)
) else (
    echo       [跳过] Gitee 预检未通过。
    set "FAILED=1"
)

set "HASH="
for /f "delims=" %%h in ('git rev-parse --short HEAD') do set "HASH=%%h"
echo.
if "%PUSHED%"=="0" (
    echo [错误] 两个仓库都没有推送成功，请根据上方返回信息排查。
    goto :fail
)
if "%FAILED%"=="1" (
    echo [部分完成] 成功推送 !PUSHED! 个仓库，提交 !HASH!；失败的仓库见上方提示。
    goto :cleanup
)
echo [完成] 已推送到 GitHub 与 Gitee（%BRANCH%），提交 !HASH!
goto :cleanup

:ensure_remote
git remote get-url %~1 >nul 2>&1
if errorlevel 1 (
    git remote add %~1 %~2
    echo [信息] 已关联远程 %~1。
) else (
    set "CUR=%~2"
    set "OLD="
    for /f "delims=" %%r in ('git remote get-url %~1') do set "OLD=%%r"
    if /i not "!OLD!"=="!CUR!" (
        git remote set-url %~1 %~2
        echo [信息] 远程 %~1 地址已更新为 %~2
    )
)
exit /b 0

:push_one
set "R=%~1"
set "LABEL=%~2"
echo       推送到 %LABEL%（%R%）...
set "PUSH_OUT=%TEMP%\bpa_push_%RANDOM%.txt"
git push -u %R% %BRANCH% >"%PUSH_OUT%" 2>&1
set "RC=%errorlevel%"
chcp 65001 >nul
type "%PUSH_OUT%"
chcp 936 >nul
if "%RC%"=="0" (
    del /q "%PUSH_OUT%" >nul 2>&1
    echo       %LABEL% 推送成功。
    exit /b 0
)
findstr /i /c:"non-fast-forward" /c:"rejected" /c:"fetch first" "%PUSH_OUT%" >nul 2>&1
if errorlevel 1 (
    del /q "%PUSH_OUT%" >nul 2>&1
    echo       %LABEL% 推送失败，请查看上方返回信息。
    exit /b 1
)
echo       %LABEL% 远程有新提交，先同步再推送...
del /q "%PUSH_OUT%" >nul 2>&1
git pull --rebase %R% %BRANCH%
if errorlevel 1 (
    echo       %LABEL% 同步失败：请手动解决冲突后再执行 push.bat。
    exit /b 1
)
git push -u %R% %BRANCH%
if errorlevel 1 (
    echo       %LABEL% 推送仍然失败。
    exit /b 1
)
echo       %LABEL% 同步后推送成功。
exit /b 0

:precheck_failed
echo.
echo [提示] GitHub / Gitee 均无法访问或地址有误：
echo        - 确认地址：GitHub 为 https://github.com/lxxvah/bpa_auto_calib.git
echo                    Gitee  为 https://gitee.com/lxxvah/bpa_auto_calib.git
echo        - Repository not found：地址不对，或私有仓库未登录
echo        - Could not connect / timed out：网络问题，可用 push.bat -proxy ^<代理^>
echo        - 若提示 Authentication failed / Incorrect username or password：
echo          · 清理旧凭据后重试：printf "protocol=https
host=gitee.com

" ^| git credential reject
echo          · Gitee 密码请使用「私人令牌」，不要使用登录密码
echo          · 或改用 SSH：git remote set-url gitee git@gitee.com:lxxvah/bpa_auto_calib.git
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
