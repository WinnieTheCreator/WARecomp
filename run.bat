@echo off
rem One-click setup + build + serve for WARecomp on Windows.
rem
rem Usage:
rem   run.bat                     Auto-detect inputs/tools, build if needed, and serve
rem   run.bat "C:\path\game.iso"   Use a specific ISO for the one-time extraction
rem   run.bat --rebuild            Force translation regeneration and rebuild
rem
rem Environment overrides: WA_ISO, WA_UPDATE, GHIDRA_HOME, EMSDK, PORT, JOBS,
rem OPEN_BROWSER. Missing files/tools are searched for and prompted for.

setlocal EnableExtensions
for %%I in ("%~dp0.") do set "ROOT=%%~fI"
cd /d "%ROOT%"

set "PY=%ROOT%\.venv\Scripts\python.exe"

if not exist "%PY%" (
    echo [setup] Creating Python virtual environment...
    where python >nul 2>nul
    if errorlevel 1 (
        where py >nul 2>nul
        if errorlevel 1 (
            echo [ERROR] Python 3 was not found. Install Python 3.11 or newer and try again.
            exit /b 1
        )
        py -3 -m venv "%ROOT%\.venv"
    ) else (
        python -m venv "%ROOT%\.venv"
    )
    if errorlevel 1 (
        echo [ERROR] Could not create .venv.
        exit /b 1
    )
)

if not exist "%ROOT%\.venv\.wa-ready" (
    echo [setup] Installing Python dependencies...
    "%PY%" -m pip install --upgrade pip
    if errorlevel 1 (
        echo [ERROR] pip upgrade failed.
        exit /b 1
    )
    "%PY%" -m pip install -r "%ROOT%\kit\requirements-dev.txt"
    if errorlevel 1 (
        echo [ERROR] Installing Python dependencies failed.
        exit /b 1
    )
    > "%ROOT%\.venv\.wa-ready" echo ready
)

"%PY%" -u "%ROOT%\tools\quickstart.py" %*
set "RC=%ERRORLEVEL%"
endlocal & exit /b %RC%
