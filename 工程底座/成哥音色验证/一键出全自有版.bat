@echo off
chcp 65001 >nul
setlocal
set "BASE=%~dp0"
set "PY=C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe"
set "OUT=%BASE%成哥形象音色全自有版_20261127.mp4"

echo ============================================================
echo   成哥实例 · 一键出片（形象 + 音色全自有版）
echo ============================================================
echo.
echo [1/3] 检查渲染后端 35005 ...
curl -s -m 6 -o nul -w "%%{http_code}" http://127.0.0.1:35005/algorithm/status/ > "%TEMP%\aiv_35005.txt"
set /p CODE=<"%TEMP%\aiv_35005.txt"
if "%CODE%"=="200" goto :READY
echo.
echo [X] 后端未就绪（HTTP %CODE%）。
echo     - HTTP 000 = 引擎没启动
echo     - HTTP 401 = 只直拉了 KrLongAI.exe（缺票据令牌），不是完整 GUI 启动
echo.
echo   请先在「爆款口播视频智能体」界面里点「启动视频服务」，
echo   等 35005 恢复为 HTTP 200 后，再双击本文件。
echo.
pause
exit /b 1

:READY
echo       后端就绪。
echo [2/3] 渲染中（成哥坐姿形象 + 成哥音色配音，约 1-3 分钟）...
"%PY%" "%BASE%..\run_talk.py" --audio "%BASE%成哥音色_口播配音.wav" --model "成哥坐姿_20261127.mp4" --out "%OUT%" --timeout 600 --interval 5
if errorlevel 1 (
  echo [X] 渲染失败，请把上面的报错发给成哥。
  pause
  exit /b 1
)
echo [3/3] 校验成片 ...
ffprobe -v error -show_entries stream=codec_name,width,height -show_entries format=duration,size -of default=nw=1 "%OUT%"
echo.
echo [OK] 成片已生成：
echo      %OUT%
echo.
pause
endlocal
