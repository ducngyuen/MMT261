@echo off
setlocal
cd /d "%~dp0"

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import simpy, streamlit, pandas, plotly, yaml, numpy, matplotlib" >nul 2>&1
    if not errorlevel 1 (
        "%VENV_PY%" "%~dp0run_simulator.py" %*
        goto :done
    )
    echo [EdgeBackfill Lab] Existing .venv is incomplete or from another PC. Preparing environment...
)

set "SYS_PY="
where py >nul 2>&1
if not errorlevel 1 (
    py -3 -c "import sys" >nul 2>&1
    if not errorlevel 1 set "SYS_PY=py -3"
)

if not defined SYS_PY (
    where python >nul 2>&1
    if not errorlevel 1 (
        python -c "import sys" >nul 2>&1
        if not errorlevel 1 set "SYS_PY=python"
    )
)

if not defined SYS_PY (
    where python3 >nul 2>&1
    if not errorlevel 1 (
        python3 -c "import sys" >nul 2>&1
        if not errorlevel 1 set "SYS_PY=python3"
    )
)

if not defined SYS_PY (
    echo.
    echo [ERROR] Khong tim thay Python 3 tren may tinh nay / Python 3 not found.
    echo Vui long cai Python 3.10+ tu https://www.python.org/downloads/
    echo va nho tich chon "Add Python to PATH" khi cai dat.
    echo.
    pause
    exit /b 1
)

echo [EdgeBackfill Lab] Using %SYS_PY% to create .venv, install requirements.txt, and launch dashboard...
%SYS_PY% "%~dp0run_simulator.py" %*

:done
if errorlevel 1 (
    echo.
    echo [EdgeBackfill Lab] Chuong trinh ket thuc voi ma loi %errorlevel%.
    pause
)
endlocal
