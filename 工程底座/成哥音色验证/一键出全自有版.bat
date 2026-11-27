@echo off
chcp 65001 >nul
setlocal
set "BASE=%~dp0"
set "PY=C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe"
set "ENGINE=C:\qiboshi\4.0\MetaHuman-V2\resources\backend"
rem 情绪与文案匹配：商业爆款案例口播用「激昂」（有气势/号召力），
rem 不要用「高兴」（喜庆轻浮）；想换沉稳干货调就改成 _平静版.wav
set "AUDIO=%BASE%成哥音色_口播配音_激昂版.wav"
set "OUT=%BASE%成哥形象音色全自有版_激昂版_20261127.mp4"
set "MODEL=成哥坐姿_20261127.mp4"

echo ============================================================
echo   成哥实例 · 一键出片（形象 + 声音 + 情绪 全自有版）
echo   全程无需启动商业软件 GUI
echo ============================================================
echo.

echo [1/5] 检查 35005 是否在线 ...
curl -s -m 5 -o nul -w "%%{http_code}" http://127.0.0.1:35005/algorithm/status/ > "%TEMP%\aiv_p.txt"
set /p CODE=<"%TEMP%\aiv_p.txt"
if "%CODE%"=="200" goto :SERVICES
echo     35005 未在线，启动后端（KRL_WORKAUTH_MODE=off 免鉴权）...
pushd "%ENGINE%"
start "KRL-Backend" /min cmd /c "set KRL_WORKAUTH_MODE=off && KrLongAI.exe"
popd
echo     等待后端就绪 ...
set /a N=0
:WAITPORT
set /a N+=1
if %N% GTR 30 goto :PORTFAIL
curl -s -m 3 -o nul -w "%%{http_code}" http://127.0.0.1:35005/algorithm/status/ > "%TEMP%\aiv_p.txt"
set /p CODE=<"%TEMP%\aiv_p.txt"
if "%CODE%"=="200" goto :SERVICES
ping -n 3 127.0.0.1 >nul
goto :WAITPORT
:PORTFAIL
echo [X] 后端启动超时，请检查 engine 路径。
pause & exit /b 1

:SERVICES
echo     后端就绪。
echo [2/5] 启动 TTS 服务 v2_voice ...
curl -s -m 200 -X POST -H "Content-Type: application/json" -d "{\"type\":\"v2_voice\"}" http://127.0.0.1:35005/algorithm/start/
echo.
echo [3/5] 启动视频渲染服务 video_sync ...
curl -s -m 300 -X POST -H "Content-Type: application/json" -d "{\"type\":\"video_sync\"}" http://127.0.0.1:35005/algorithm/start/
echo.
echo [4/5] 渲染中（成哥形象 + 激昂情绪成哥音色，约 1 分钟）...
"%PY%" -u "%BASE%..\run_talk.py" --audio "%AUDIO%" --model "%MODEL%" --out "%OUT%" --timeout 600 --interval 5
if errorlevel 1 (
  echo [X] 渲染失败，请把上面的报错发给成哥。
  pause & exit /b 1
)
echo [5/5] 校验成片 ...
ffprobe -v error -show_entries stream=codec_name,width,height -show_entries format=duration,size -of default=nw=1 "%OUT%"
echo.
echo [OK] 成片已生成：
echo      %OUT%
echo.
pause
endlocal
