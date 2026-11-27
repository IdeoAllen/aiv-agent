@echo off
chcp 65001 >nul
title AI Video Agent - Unified Base (:8765)
cd /d "%~dp0..\ai-video-agent"
set AIV_PORT=8765
set AIV_LEGACY_DIR=%~dp0..\AIAgent-clone
set PYTHONUTF8=1
echo Starting unified base on http://127.0.0.1:8765/
echo   /            = engineering UI (6 themes, login required)
echo   /classic/    = 4.0 classic UI (no login)
echo.
"C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8765
echo.
echo Server stopped.
pause
