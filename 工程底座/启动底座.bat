@echo off
chcp 65001 >nul
title 爆款口播智能体 - 零配置独立包 (:8765)
rem 统一入口转发到独立发行包；不再依赖开发机上的 Python / ffmpeg / 服务
set "PKG=%~dp0发行包\爆款口播智能体"
if not exist "%PKG%\runtime\python.exe" (
  echo [提示] 独立包尚未构建，正在执行构建（约 1 分钟）...
  "C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe" "%~dp0发行包\build_release.py"
  if errorlevel 1 ( pause & exit /b 1 )
)
if not exist "%PKG%\runtime\python.exe" (
  echo [错误] 构建失败，缺少 %PKG%\runtime\python.exe
  pause & exit /b 1
)
echo   /            = 工程版（6 主题，登录 review_v9）
echo   /classic/    = 经典 4.0 皮肤（免登录）
echo.
call "%PKG%\启动.bat"
