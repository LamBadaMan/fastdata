@echo off
rem fastdata - start the server in this window. Stop it with Ctrl+C or by closing the window.
rem Each start first brings the Python environment in line with uv.lock (quick when nothing
rem changed), so after getting new code, starting again is all it takes to update.
setlocal
cd /d "%~dp0"
title fastdata server

rem blpapi only exists for x64 Windows, so the server always uses an x64 Python.
set "UV_PYTHON=cpython-3.12-windows-x86_64-none"

where uv >nul 2>nul || set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul || (
    echo uv is not installed. Run once:  powershell -ExecutionPolicy Bypass -File scripts\install.ps1
    pause
    exit /b 1
)

if "%FASTDATA_PORT%"=="" set "FASTDATA_PORT=8000"
echo Starting fastdata on port %FASTDATA_PORT%. Stop it with Ctrl+C or by closing this window.
echo.
uv run --frozen uvicorn app.main:app --host 0.0.0.0 --port %FASTDATA_PORT%
echo.
echo fastdata has stopped.
pause
