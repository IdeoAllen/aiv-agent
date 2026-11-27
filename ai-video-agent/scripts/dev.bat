@echo off
REM ============================================================
REM  AI Video Agent - Windows one-click dev launcher (Phase 1)
REM  Starts FastAPI backend on 127.0.0.1:8765.
REM  Override python with: set AIV_PYTHON=D:\path\to\python.exe
REM  Admin: run "python scripts\build_public_key.py" once to
REM         inject public key, then "python scripts\issue_code.py".
REM ============================================================
chcp 65001 >nul
setlocal
cd /d "%~dp0.."

if "%AIV_PYTHON%"=="" set "AIV_PYTHON=C:\Users\43594\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if not exist "%AIV_PYTHON%" set "AIV_PYTHON=python"

echo [AI Video Agent] Python : %AIV_PYTHON%
echo [AI Video Agent] URL    : http://127.0.0.1:8765
echo [AI Video Agent] API    : http://127.0.0.1:8765/docs
echo [AI Video Agent] Press Ctrl+C to stop.
echo.

"%AIV_PYTHON%" -m uvicorn app.main:app --host 127.0.0.1 --port 8765
endlocal
