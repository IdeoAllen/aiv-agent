@echo off
chcp 65001 >nul
title 一念口播智能体（统一启动入口）
setlocal EnableExtensions

rem ============================================================
rem  「启动系统.bat」 —— 5.8 一念口播智能体 唯一启动入口
rem  全部路径基于本文件所在目录推导，不写死任何绝对路径。
rem  做三件事：
rem    1) 清理桌面端可能继承的 ELECTRON_RUN_AS_NODE（否则 exe 报 bad option），
rem       并把端口统一固定为 8765，避免环境变量把窗口带偏。
rem    2) 精确停止 8765 上的旧后端 python（只停「监听 127.0.0.1:8765
rem       且进程名为 python.exe」的 PID，不碰 5.7 元乘画布、
rem       商业引擎 35005 / 9880、以及任何其它进程）。
rem       目的：main.cjs 有「health 命中即复用已有服务」逻辑，
rem       不停旧服务的话，双击 exe 窗口仍连旧代码，改过的东西不生效。
rem    3) 启动发行包内唯一正式入口 一念口播智能体.exe（Electron 原生桌面窗口）。
rem  客户拿到独立发行包时，直接双击包内 一念口播智能体.exe 即可，无需本脚本。
rem ============================================================

set "ROOT=%~dp0"
set "PKG=%ROOT%工程底座\发行包\一念口播智能体"
set "EXE=%PKG%\一念口播智能体.exe"
if not exist "%EXE%" (
  set "PKG=%ROOT%工程底座\发行包\爆款口播智能体"
  set "EXE=%PKG%\叙影.exe"
)
rem ADR-0085 兼容存量旧名包（旧目录 / 旧 exe）：重打包出新名后回落自动失效

if not exist "%EXE%" (
  echo.
  echo [错误] 未找到 一念口播智能体.exe（存量旧名包为 叙影.exe）
  echo   期望位置：%EXE%
  echo   请确认发行包完整：工程底座\发行包\一念口播智能体\ 或 爆款口播智能体\
  echo.
  pause
  exit /b 1
)

rem ---- 1) 统一端口 + 清理环境变量污染 ----
set "AIV_PORT=8765"
set "ELECTRON_RUN_AS_NODE="

rem ---- 1b) 显式禁用复刻对象 4.0 程序调用（ADR-0122 · 2026-12-05 成哥拍板）----
rem 工程版不再读取「兼容引擎路径.txt」、不设 AIV_METAHUMAN_EXE / AIV_COMPAT_EXE，
rem 不拉起任何第三方 exe、不请求 35005。AIV_M40_DISABLE=1 为 ADR-0015 现成
rem 离线自足开关，使 m40.online / ensure_running / tts_ready / avatar_ready
rem 一律返回 False，全流程走本地兜底（edge-tts / SAPI + photo 底片）。
rem 工程底座/兼容引擎路径.txt 保留作历史证据，但本脚本不再读取；客户发行包
rem 启动脚本本就不带 EXE 挂载，不受本段影响（ADR-0116）。
set "AIV_M40_DISABLE=1"
set "AIV_METAHUMAN_EXE="
set "AIV_COMPAT_EXE="

rem ---- 1c) 数字人真唇形：可插拔 provider（ADR-0124 · 终极目标）----
rem 产品不预设任何地址/端口/权重路径 —— 零配置双击即可出片（photo 静态底片兜底）。
rem 需要真唇形时，按自己机器能力二选一，在下面显式设置（或设成系统环境变量）：
rem   A) 客户自部署开源权重服务（ComfyUI 兼容协议）：
rem      set "AIV_LIPSYNC_PROVIDER=comfy"
rem      set "AIV_LIPSYNC_URL=http://127.0.0.1:自己的端口"
rem   B) 客户机跑不动大模型、改用自费云 API（效果相同、费用自担）：
rem      set "AIV_LIPSYNC_PROVIDER=api"
rem      set "AIV_LIPSYNC_URL=https://自己的云API"
rem      set "AIV_LIPSYNC_KEY=自己的密钥"
rem 不配任何一项 → 零配置本地出片；配了但服务不可用 → 自动回落，绝不卡死。
rem 兼容存量变量 AIV_SELF_LIPSYNC_URL（等价 comfy），产品不再写死任何本机地址。

rem ---- 2) 精确停止 8765 上的旧后端，确保加载最新代码 ----
for /f "tokens=5" %%P in ('netstat -ano ^| findstr "127.0.0.1:8765" ^| findstr /I "LISTENING"') do (
  for /f "tokens=1" %%N in ('tasklist /FI "PID eq %%P" /NH 2^>nul ^| findstr /I "python.exe"') do (
    echo [启动] 停止旧服务 PID %%P ^(%%N^)，确保窗口加载最新代码...
    taskkill /PID %%P /F >nul 2>&1
  )
)

rem 若 8765 仍被占用（非 python 的其它程序），不擅自处理，只给提示
netstat -ano | findstr "127.0.0.1:8765" | findstr /I "LISTENING" >nul
if not errorlevel 1 (
  echo [提示] 8765 仍被其它程序占用；若窗口提示连接失败，请关闭该程序后重试。
)

rem ---- 3) 启动唯一正式入口 ----
echo.
echo ==========================================================
echo   一念口播智能体
echo   正在打开原生桌面窗口，启动过程有进度条过渡页...
echo.
echo   工程版  http://127.0.0.1:8765/          ^(review_v9 / ReviewV9!2026^)
echo   经典版  http://127.0.0.1:8765/classic/  ^(免登录^)
echo   关闭窗口即自动停止服务，不留残留进程
echo ==========================================================
echo.
rem === ADR-0126 B 方案：包内唇形+音色能力层（零本机依赖、无 GPU 自动回落）===
if exist "%PKG%\capabilities\launch.py" (
  "%PKG%\runtime\python.exe" "%PKG%\capabilities\launch.py" >> "%PKG%\capabilities\logs\launch.log" 2>&1
  if exist "%PKG%\capabilities\ports.bat" call "%PKG%\capabilities\ports.bat"
)
start "" /D "%PKG%" "%EXE%"

rem 本窗口短暂保留便于看到提示，随后自动关闭，不阻塞桌面窗口
timeout /t 3 >nul
endlocal
exit /b 0
