@echo off
chcp 65001 >nul
title 打包 · 一念口播智能体
setlocal
cd /d "%~dp0"
set "PY=python"

:menu
echo ============================================================
echo   一念口播智能体 · 打包
echo ------------------------------------------------------------
echo   1  本地大包     桌面窗口 一念口播智能体.exe + 随包单模型（不联网、零密钥）
echo   2  云端服务包   纯服务、不带模型，客户自己配三方服务
echo   3  两个都出
echo   4  先重建公共骨架，再两个都出（改过 server/ 或 runtime 依赖时用）
echo   0  退出
echo ============================================================
set "CH="
set /p "CH=请选择 [0-4]: "
if "%CH%"=="1" goto local
if "%CH%"=="2" goto cloud
if "%CH%"=="3" goto both
if "%CH%"=="4" goto rebuild
if "%CH%"=="0" goto end
echo 输入无效，请重新选择。
echo.
goto menu

:local
"%PY%" 打包.py local
goto done

:cloud
"%PY%" 打包.py cloud
goto done

:both
"%PY%" 打包.py both
goto done

:rebuild
"%PY%" 打包.py both --rebuild-base
goto done

:done
echo.
echo 关闭本窗口即可。
pause
goto end

:end
endlocal
