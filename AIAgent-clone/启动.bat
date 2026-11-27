@echo off
chcp 65001 >nul
cd /d %~dp0
echo ============================================
echo   口播智能体 4.0（本地版）
echo   前置：先运行 D:\Models\llm\启动Ollama.bat
echo   地址：http://127.0.0.1:8765
echo ============================================
echo.
netstat -ano | findstr ":8765" | findstr LISTENING >nul
if %errorlevel%==0 (
  echo 端口 8765 已在监听，直接打开页面。
  start "" http://127.0.0.1:8765
  pause
  exit /b
)
start "" /b cmd /c "timeout /t 5 >nul & start "" http://127.0.0.1:8765"
"C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe" app.py
echo.
echo 服务已退出。
pause
