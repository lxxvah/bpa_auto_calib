@echo off
setlocal
cd /d "%~dp0"
title BPA700 Build Tool

echo ===================================================
echo        BPA700 Auto Build and Package Tool
echo ===================================================
echo.

set "MODE=%~1"
if "%MODE%"=="" set "MODE=all"
if /i "%MODE%"=="all" goto :mode_ok
if /i "%MODE%"=="single" goto :mode_ok
if /i "%MODE%"=="dir" goto :mode_ok
echo [Usage] build.bat [single ^| dir ^| all]
echo   single  build slim single-file EXE only (smallest, recommended)
echo   dir     build onedir EXE and installer only
echo   all     build single-file + onedir + installer (default)
echo.
pause
exit /b 1

:mode_ok
python --version >nul 2>&1
if errorlevel 1 goto :no_python
python -c "import PyInstaller" >nul 2>&1
if errorlevel 1 goto :no_pyinstaller

set "PYTHONUTF8=1"
set "APP_VERSION="
for /f "usebackq delims=" %%v in (`python -c "import version; print(version.APP_VERSION)" 2^>nul`) do set "APP_VERSION=%%v"
if not defined APP_VERSION goto :no_version

echo   Version : v%APP_VERSION%
echo   Mode    : %MODE%
echo.

python build.py %MODE%
if errorlevel 1 goto :build_fail

echo.
echo Build finished. Press any key to exit...
pause >nul
exit /b 0

:no_python
echo [ERROR] Python not found. Please install Python and add it to PATH.
pause
exit /b 1

:no_pyinstaller
echo [ERROR] PyInstaller not installed. Run: python -m pip install pyinstaller
pause
exit /b 1

:no_version
echo [ERROR] Failed to read APP_VERSION from version.py.
echo         Please check version.py and make sure it defines APP_VERSION.
pause
exit /b 1

:build_fail
echo.
echo [FAILED] Build failed. Please check the log above.
pause
exit /b 1
