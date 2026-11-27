# -*- coding: utf-8 -*-
"""
爆款口播智能体 · 本地 exe 启动壳
==================================================================
由 PyInstaller (--onefile --windowed) 编译为包根目录的「爆款口播智能体.exe」。

职责（全程零配置、无黑框）：
  1. 以 exe 自身所在目录为包根，拼出 runtime / server / classic / data 全部相对路径；
  2. 若 8765 已有本包服务在跑 -> 直接复用并打开界面（不重复起进程）；
  3. 否则后台拉起包内 python.exe -m uvicorn（隐藏控制台窗口）；
  4. 轮询 /api/health 直到就绪，自动打开默认浏览器；
  5. 驻留一个系统托盘图标，右键「打开界面 / 经典界面 / 退出并停止服务」；
  6. 退出时终止自己拉起的子进程，绝不残留后台 python。

约定：exe 必须与 runtime/ server/ classic/ 同级；不含任何绝对路径或环境变量依赖。
构建期自测：设 AIV_LAUNCHER_SELFTEST=1 时不起浏览器/托盘，起服务后写标记并常驻，
            由外部 curl 校验后 kill（用于全站验收的冒烟）。
"""
from __future__ import annotations

import os
import sys
import time
import socket
import subprocess
import webbrowser
from pathlib import Path

APP_NAME = "爆款口播智能体"
PORT = 8765
URL = "http://127.0.0.1:%d/" % PORT
URL_CLASSIC = "http://127.0.0.1:%d/classic/" % PORT

# exe 所在目录 = 包根（PyInstaller onefile 下 sys.executable 就是 exe 本身路径）
BASE = Path(sys.executable).resolve().parent
RUNTIME = BASE / "runtime"
PY = RUNTIME / "python.exe"
SERVER = BASE / "server"
CLASSIC = BASE / "classic"
DATA = BASE / "data"
SITE = RUNTIME / "Lib" / "site-packages"
LOG = DATA / "launcher.log"

_CREATE_NO_WINDOW = 0x08000000  # Windows CREATE_NO_WINDOW
_OWNED_PROC: subprocess.Popen | None = None  # 本壳拉起的服务进程（退出时需回收）


def log(msg: str) -> None:
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _http_ok(path: str, timeout: float = 1.0) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def port_open() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.5):
            return True
    except OSError:
        return False


def build_env() -> dict:
    env = os.environ.copy()
    env["AIV_PORT"] = str(PORT)
    env["AIV_LEGACY_DIR"] = str(CLASSIC)
    env["AIV_DATA_DIR"] = str(DATA)
    env["PYTHONPATH"] = os.pathsep.join([str(SERVER), str(CLASSIC), str(SITE)])
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def start_server() -> subprocess.Popen:
    if not PY.is_file():
        raise RuntimeError("缺少自带运行时 runtime\\python.exe，请重新解压完整安装包。")
    if not (SERVER / "app" / "main.py").is_file():
        raise RuntimeError("缺少服务端 server\\app\\main.py，安装包不完整。")
    DATA.mkdir(parents=True, exist_ok=True)
    lf = LOG.open("a", encoding="utf-8")
    args = [str(PY), "-m", "uvicorn", "app.main:app",
            "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning"]
    kw = dict(cwd=str(SERVER), env=build_env(), stdout=lf, stderr=subprocess.STDOUT)
    if os.name == "nt":
        kw["creationflags"] = _CREATE_NO_WINDOW
    return subprocess.Popen(args, **kw)


def stop_owned() -> None:
    global _OWNED_PROC
    p = _OWNED_PROC
    if p is None or p.poll() is not None:
        return
    try:
        p.terminate()
        p.wait(timeout=6)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
    log("已停止本壳拉起的服务 pid=%s" % p.pid)
    _OWNED_PROC = None


def boot() -> str:
    """返回 'reused'（复用已有服务）或 'started'（本壳新起）。"""
    global _OWNED_PROC
    if _http_ok("/api/health"):
        log("8765 已有就绪服务，直接复用")
        return "reused"
    if port_open():
        raise RuntimeError("8765 端口被其它程序占用且不是本服务，请关闭占用程序后重试。")
    _OWNED_PROC = start_server()
    log("已拉起服务 pid=%s" % _OWNED_PROC.pid)
    deadline = time.time() + 120
    while time.time() < deadline:
        if _OWNED_PROC.poll() is not None:
            raise RuntimeError("服务进程提前退出（详见 data/launcher.log），可能缺少依赖或端口冲突。")
        if _http_ok("/api/health"):
            log("服务就绪 /api/health=200")
            return "started"
        time.sleep(0.5)
    stop_owned()
    raise RuntimeError("服务 120s 未就绪（详见 data/launcher.log）。")


# ---------------------------------------------------------------- 托盘 UI
def tray_main() -> None:
    """系统托盘图标：无控制台窗口，右键菜单操作，退出时回收子进程。"""
    try:
        import pystray
        from PIL import Image, ImageDraw
    except Exception as e:
        log("托盘依赖不可用(%r)，回退为无托盘常驻；关闭请用任务管理器" % e)
        # 无托盘时保持进程存活（否则服务会被一并回收）
        while True:
            time.sleep(3600)
        return

    # 生成 64x64 托盘图标（深空蓝底 + 白色播放三角/圆点）
    img = Image.new("RGB", (64, 64), (24, 33, 64))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), radius=14, fill=(37, 99, 235))
    d.polygon([(26, 20), (26, 44), (46, 32)], fill=(255, 255, 255))

    def on_open(icon, item):
        webbrowser.open(URL)

    def on_classic(icon, item):
        webbrowser.open(URL_CLASSIC)

    def on_log(icon, item):
        try:
            os.startfile(str(LOG))  # noqa
        except Exception:
            pass

    def on_quit(icon, item):
        log("用户退出托盘")
        icon.stop()
        stop_owned()

    menu = pystray.Menu(
        pystray.MenuItem("打开工程版界面", on_open, default=True),
        pystray.MenuItem("打开 4.0 经典界面", on_classic),
        pystray.MenuItem("查看启动日志", on_log),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出并停止服务", on_quit),
    )
    icon = pystray.Icon(APP_NAME, img, APP_NAME + " · 运行中 127.0.0.1:%d" % PORT, menu)
    try:
        icon.run()
    finally:
        stop_owned()


# ---------------------------------------------------------------- 错误提示（无黑框）
def fatal(msg: str) -> None:
    log("FATAL: " + msg)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            0, msg + "\n\n日志：%s" % LOG, APP_NAME + " 启动失败", 0x10)
    except Exception:
        pass


def main() -> int:
    log("=== launcher 启动 base=%s ===" % BASE)
    selftest = os.environ.get("AIV_LAUNCHER_SELFTEST") == "1"
    try:
        how = boot()
    except Exception as e:
        fatal(str(e))
        return 1

    if selftest:
        # 构建期/验收冒烟：写标记、不开浏览器、不进托盘，常驻等待外部 kill
        try:
            (DATA / "launcher_selftest.ok").write_text(
                "mode=%s pid=%s\n" % (how, _OWNED_PROC.pid if _OWNED_PROC else "reused"),
                encoding="utf-8")
        except Exception:
            pass
        log("SELFTEST 就绪，常驻等待外部校验")
        while True:
            time.sleep(1)

    try:
        webbrowser.open(URL)
    except Exception as e:
        log("打开浏览器失败: %r" % e)
    tray_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
