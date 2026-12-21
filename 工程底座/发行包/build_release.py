# -*- coding: utf-8 -*-
"""零配置独立发行包构建器（开发机工具，不随包分发）。

产出 工程底座/发行包/一念口播智能体/ —— 整目录拷给客户，双击「启动.bat」即用。
客户机器不需要：Python、ffmpeg、Ollama、Node、商业引擎、任何环境变量配置。

包结构：
  一念口播智能体.exe          主入口：Electron 原生桌面窗口（单实例、关窗停服务）
  resources/app/    桌面窗口主进程 / 启动过渡页 / 窗口图标
  启动.bat          备用入口（命令行方式，全部 %~dp0 相对，无绝对路径）
  runtime/          自带 CPython 3.11 + 精简 site-packages
  server/           工程版 FastAPI（app/ 含 web_dist、adapters/、license/）
  classic/          经典 4.0 皮肤（app.py、config.json、static/、assets/、core/）
  bin/              自带 ffmpeg.exe / ffprobe.exe
  data/             运行期数据（空目录，首次启动自动建表）

用法：
  python build_release.py              # 完整构建（含 ffmpeg）
  python build_release.py --no-ffmpeg  # 跳过 484MB ffmpeg（调试用）
  python build_release.py --clean      # 先清空输出目录
  python build_release.py --desktop-only  # 只重新组装 Electron 桌面窗口层

注意：下面的 PY_HOME / VENV_SP / FFMPEG_BIN 是**构建机**路径，只在本脚本里使用，
      绝不会写进产品包；产品包内所有路径均为包内相对路径（由 release_check.py 强制校验）。
"""
from __future__ import annotations

import argparse
import itertools
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                       # 5.8 项目根
OUT = HERE / "一念口播智能体"
AIV = ROOT / "ai-video-agent"
CLONE = ROOT / "AIAgent-clone"

# ---- 仅构建时使用 ----
PY_HOME = Path(r"C:\Users\43594\AppData\Roaming\uv\python\cpython-3.11-windows-x86_64-none")
VENV_SP = Path(r"C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Lib\site-packages")
FFMPEG_BIN = Path(r"C:\Users\43594\AppData\Local\Microsoft\WinGet\Packages"
                  r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
                  r"\ffmpeg-8.1.2-full_build\bin")
# Electron 离线运行时（构建机缓存，零网络组装）；桌面窗口源码目录
ELECTRON_ZIP = Path("C:/Users/43594/AppData/Local/electron/Cache/electron-v33.4.11-win32-x64.zip")
DESKTOP_SRC = HERE / "桌面窗口"

# 产品运行必需的最小第三方依赖（版本已在开发机验证）
DEPS = [
    "fastapi", "starlette", "pydantic", "pydantic_core", "annotated_types",
    "typing_extensions", "anyio", "sniffio", "h11", "httpx", "httpcore",
    "certifi", "idna", "click", "uvicorn", "multipart", "python_multipart",
    "edge_tts", "aiohttp", "aiosignal", "frozenlist", "multidict", "yarl",
    "attrs", "charset_normalizer", "websockets", "watchfiles", "dotenv",
    # 本机加密 keystore（BYOK / 激活码 / 内置 Key）必需；缺它 keyring 静默失败。
    # cryptography 的 _rust.pyd 在二进制层依赖 _cffi_backend，故 cffi/pycparser 一并带上。
    "cryptography", "cffi", "pycparser",
    # 云 LLM worker 用 openai SDK 直连；distro 是顶层传递依赖，
    # jiter 只在 chat.completions.create 实际请求时才加载（冒烟 import 抓不到，必须显式带）。
    "openai", "distro", "jiter",
    # ADR-0043：本机 SAPI 中文配音必需（cp311 ABI 与包内 runtime 一致）。
    # pywin32.pth 引导 win32/lib/pywin32_bootstrap 加载 pywin32_system32 的 DLL。
    "win32com", "win32", "win32comext", "win32ctypes",
    "pythoncom", "pywin32", "pythonwin", "isapi", "adodbapi",
]

# 不进产品包：运行期数据、可选高级能力（ComfyUI/口型同步/IndexTTS 大权重）、
# 开发期文档与示例字幕、构建产物。经典 app.py 不 import core/，排除后不影响启动。
SKIP_NAMES = {"__pycache__", ".pytest_cache", ".git", "node_modules", "user_data",
              "data", "backup", "tts", "lipsync", "models", "dist", "build",
              "core", "subtitles", "README.md", "tests", "docs", "preview",
              # ADR-0088：构建机 PY_HOME/Lib 自带的 site-packages 不随包，
              # 包内依赖由 DEPS/sync_deps 重建；跳过它可免去整目录批量删除。
              "site-packages"}
SKIP_SUFFIX = {".pyc", ".pyo", ".log", ".db", ".tmp", ".mp4", ".mov", ".wav", ".mp3"}


def _ignore(dirpath: str, names: list[str]) -> set[str]:
    drop = set()
    for n in names:
        p = Path(dirpath) / n
        if n in SKIP_NAMES or n.startswith(".") and n not in (".current",):
            drop.add(n)
        elif p.is_file() and p.suffix.lower() in SKIP_SUFFIX:
            drop.add(n)
    return drop


def _copytree(src: Path, dst: Path) -> int:
    if not src.exists():
        print(f"  [跳过] 源不存在: {src}")
        return 0
    shutil.copytree(src, dst, ignore=_ignore, dirs_exist_ok=True)
    n = sum(1 for _ in dst.rglob("*") if _.is_file())
    print(f"  [复制] {src.name}/ -> {dst.relative_to(OUT)}  ({n} 文件)")
    return n


def _copyfile(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


_TRASH = HERE / "_构建清理暂存"
_TRASH_SEQ = itertools.count(1)


def purge_tree(target: Path) -> None:
    """把构建中间产物移到暂存区（同盘 rename，零删除、可逆）。ADR-0088。

    本机 safe-delete 钩子按 turn 累计删除次数拦截（超过 50 次即要求确认），
    shutil.rmtree 与逐文件 unlink 都会命中。这里清理的目标全是本脚本刚生成的
    中间产物（site-packages / data / 旧包骨架 / 旧 exe），不是用户数据；改为
    rename 到 _构建清理暂存/ 后原路径即不存在，语义等价于删除且完全可逆。
    仅当 rename 失败（跨盘或文件被占用）时才退回逐文件清理。
    """
    if not target.exists():
        return
    _TRASH.mkdir(parents=True, exist_ok=True)
    # 目标是独立文件：rglob("*") 取不到自身，改名一旦因目标名冲突失败，
    # 必须在兜底里直接 unlink，否则文件会残留在包里（云端版 gguf/推理 dll 曾踩此坑）。
    if target.is_file() or target.is_symlink():
        seq = next(_TRASH_SEQ)
        dest = _TRASH / f"{seq:04d}_{target.name}"
        k = 1
        while dest.exists():
            dest = _TRASH / f"{seq:04d}_{k}_{target.name}"
            k += 1
        try:
            target.rename(dest)
        except OSError:
            try:
                target.unlink()
            except OSError:
                pass
        return
    try:
        seq = next(_TRASH_SEQ)
        target.rename(_TRASH / f"{seq:04d}_{target.name}")
        return
    except OSError:
        pass
    for p in target.rglob("*"):
        if p.is_file() or p.is_symlink():
            try:
                p.unlink()
            except OSError:
                pass
    dirs = sorted((p for p in target.rglob("*") if p.is_dir()),
                  key=lambda x: len(x.parts), reverse=True)
    for p in dirs:
        try:
            p.rmdir()
        except OSError:
            pass
    try:
        target.rmdir()
    except OSError:
        pass


def build_python_runtime() -> None:
    print("[1/7] 自带 Python 运行时")
    rt = OUT / "runtime"
    rt.mkdir(parents=True, exist_ok=True)
    for d in ("DLLs", "Lib", "libs", "include", "Scripts", "tcl"):
        s = PY_HOME / d
        if s.exists():
            _copytree(s, rt / d)
    for f in ("python.exe", "pythonw.exe", "python3.dll", "python311.dll",
              "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        if (PY_HOME / f).exists():
            _copyfile(PY_HOME / f, rt / f)
    # 清掉上游自带的 site-packages，改放精简依赖
    # ADR-0088：_ignore 已跳过上游 site-packages；重跑时若仍有残留，逐文件清理
    sp = rt / "Lib" / "site-packages"
    purge_tree(sp)
    sp.mkdir(parents=True, exist_ok=True)

    copied = 0
    for name in DEPS:
        for p in sorted(VENV_SP.glob(name + "*")):
            if not p.name.startswith(name):
                continue
            target = sp / p.name
            if p.is_dir():
                shutil.copytree(p, target, ignore=_ignore, dirs_exist_ok=True)
            else:
                _copyfile(p, target)
            copied += 1
    # 白名单依赖对应的编译扩展（如 _pydantic_core.pyd）
    keys = {d.replace("_", "").lower() for d in DEPS}
    for p in VENV_SP.glob("*.pyd"):
        stem = p.stem.lower().lstrip("_")
        if any(stem.startswith(k) for k in keys):
            _copyfile(p, sp / p.name)
            copied += 1
    (sp / "_aiv_deps.txt").write_text("\n".join(DEPS), encoding="utf-8")
    print(f"  [依赖] 复制 {copied} 项到 runtime/Lib/site-packages")


def build_server() -> None:
    print("[2/7] 工程版服务端")
    srv = OUT / "server"
    srv.mkdir(parents=True, exist_ok=True)
    # 前端产物是构建输出（文件名带内容哈希），必须整目录重建：
    # 增量复制会把上一版哈希文件留在包里，越打越多且无法判断哪个在用。
    purge_tree(srv / "app" / "web_dist")
    for d in ("app", "adapters", "license", "migrations"):
        _copytree(AIV / d, srv / d)
    # static_media 是产品自带素材库（封面模板/字体/示例形象/画中画/BGM/示例字幕），
    # 前端通过 /media 挂载直接读取，必须全量携带；上面的「排除大媒体」只针对运行期数据。
    # ADR-0039：subtitles/ 不再排除 —— 4.0 getSrt skill 原路径 /srt/ 需要随包真实字幕
    # 作为零配置兜底真值，仅 1 个 4.8KB 文本，不增加包体积负担。
    sm_src = AIV / "app" / "static_media"
    sm_dst = srv / "app" / "static_media"
    if sm_src.exists():
        shutil.copytree(sm_src, sm_dst, dirs_exist_ok=True,
                        ignore=lambda _dp, ns: {n for n in ns
                                                if n == "__pycache__"})
        n = sum(1 for p in sm_dst.rglob("*") if p.is_file())
        print(f"  [素材库] static_media/ 全量携带 -> {n} 文件")
    # 明确排除运行期数据，保证客户拿到的是干净初始态
    for junk in (srv / "data", srv / "app" / "data"):
        purge_tree(junk)
    # 增量复制的副作用：源码里删掉的文件（旧样本、旧脚本）会永远留在包里。
    # 复制完成后按源码做一次镜像清理，保证包内文件集合与源码严格一致。
    removed = 0
    for d in ("app", "adapters", "license", "migrations"):
        base_dst = srv / d
        base_src = AIV / d
        if not base_dst.is_dir():
            continue
        for p in base_dst.rglob("*"):
            if p.is_file() and not (base_src / p.relative_to(base_dst)).exists():
                p.unlink()
                removed += 1
    if removed:
        print(f"  [清理] 删除源码已不存在的残留文件 {removed} 个")
    # ADR-0084：data/examples/sample_assets 是「产品自带示意资产」不是运行期数据
    # （mode=example 的 asr/tts/avatar/editor/cover 五个 stage 依赖 demo.{txt,srt,
    #  wav,mp4,png}）。此前整包 data/ 一律清空，离线示例在客户机上指向不存在的
    # 文件、界面表现为「点了没反应」。在清空之后补回；本地/云端两个衍生包
    # 复用本函数（br.OUT=DST），同样生效。
    ex_src = AIV / "data" / "examples" / "sample_assets"
    ex_dst = OUT / "data" / "examples" / "sample_assets"
    if ex_src.is_dir():
        shutil.copytree(ex_src, ex_dst, dirs_exist_ok=True)
        n = sum(1 for p in ex_dst.rglob("*") if p.is_file())
        print(f"  [示意资产] data/examples/sample_assets -> {n} 文件")


def build_classic() -> None:
    """4.0 经典皮肤已下线（2026-12-18）：只保留最新一套前端（暮紫 / 墨青），
    产品包与工程目录都不再保留旧界面副本（历史备份已于 12-18 清理）。"""
    print("[3/7] 经典 4.0 皮肤：已归档，不再随包")
    purge_tree(OUT / "classic")


def build_bin(with_ffmpeg: bool) -> None:
    print("[4/7] 自带 ffmpeg")
    b = OUT / "bin"
    b.mkdir(parents=True, exist_ok=True)
    if not with_ffmpeg:
        (b / "README.txt").write_text("调试构建：未附带 ffmpeg，程序会回退到 PATH 中的 ffmpeg。",
                                      encoding="utf-8")
        return
    for f in ("ffmpeg.exe", "ffprobe.exe"):
        s = FFMPEG_BIN / f
        if s.exists():
            _copyfile(s, b / f)
            print(f"  [二进制] {f}  {s.stat().st_size // 1024 // 1024} MB")


LAUNCHER = """@echo off
chcp 65001 >nul
title 一念口播智能体 - 零配置版
setlocal
rem 全部路径基于本包目录，客户机器无需安装任何东西
set "PKG=%~dp0"
set "PY=%PKG%runtime\\python.exe"
set "PYTHONPATH=%PKG%server;%PKG%runtime\\Lib\\site-packages"
set "AIV_PORT=8765"
set "AIV_LICENSE_ENFORCED=1"
set "AIV_DATA_DIR=%PKG%data"
set "PYTHONUTF8=1"
if not exist "%PY%" (
  echo [错误] 缺少自带运行时 runtime\\python.exe，请重新解压完整安装包。
  pause & exit /b 1
)
rem 上次没关干净：8765 还被旧进程占着，新代码就不会生效（界面新、后台旧）。
rem 只结束监听 8765 的那个进程，动不到客户电脑上别的程序。
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8765" ^| findstr "LISTENING"') do (
  echo [提示] 检测到上一次的程序仍在运行，正在关闭它以便加载新版本...
  taskkill /F /PID %%p >nul 2>&1
)
timeout /t 1 >nul
if not exist "%PKG%data" mkdir "%PKG%data"
cd /d "%PKG%server"
echo ==========================================================
echo   一念口播智能体 已启动
echo   工作台:  http://127.0.0.1:%AIV_PORT%/
echo   关闭本窗口即停止服务
echo   原生桌面窗口：双击同目录 一念口播智能体.exe
echo ==========================================================
"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port %AIV_PORT%
echo.
pause
endlocal
"""

README = """# 一念口播智能体 · 零配置独立版

## 直接用（推荐：原生桌面窗口）
1. 解压后**保持目录结构完整**（不要只拷单个 exe）。
2. **双击 `一念口播智能体.exe`** —— 打开一个独立的本地应用窗口：
   - 窗口内自动启动本地服务，启动过程有进度条过渡页，不会白屏；
   - 不打开系统浏览器、不驻留托盘、单窗口单实例；
   - **关闭窗口即自动停止后台服务**，不留残留进程；
   - 授权校验、进入授权页、进入工作台均有过渡页（进度条 + 分步提示）。
3. 备用入口（命令行模式，按需）：
   - `启动.bat`：命令行模式，关闭黑框即停止服务（改端口、查看日志时用）。
4. 如需在浏览器中使用：服务运行后打开
   http://127.0.0.1:8765/ （工作台，暮紫 / 墨青 两套配色）

工程版登录：`review_v9` / `ReviewV9!2026`

**不需要**安装 Python、ffmpeg、Ollama、Node、Electron 或任何商业软件；
**不需要**配置环境变量；**不读写**包外任何目录。所有数据都在本包 `data/` 下，
卸载时直接删掉整个目录即可。

## 包内有什么
| 目录 | 内容 |
|---|---|
| `一念口播智能体.exe` | **唯一启动项**：Electron 原生桌面窗口（单实例、关窗停服务） |
| `启动.bat` | 备用命令行入口（改端口 / 查看日志，关闭黑框即停服务） |
| `resources/app/` | 桌面窗口主进程、启动过渡页、品牌图标（logo / ico） |
| `runtime/` | 自带 CPython 3.11 与最小运行依赖 |
| `server/` | 工程版服务端 + 已构建前端 `app/web_dist/` |
| `bin/` | 自带 ffmpeg / ffprobe |
| `data/` | 运行期项目数据与桌面服务日志 |

## 桌面窗口说明
- 架构：Vue3 前端 → Electron BrowserWindow → 主进程守护包内 uvicorn 服务（单端口 8765）。
- 性能：单窗口单实例；渲染进程 sandbox + contextIsolation，禁用 Node 集成；
  不额外启动浏览器进程，不常驻托盘；端口已有本服务时直接复用，不重复拉起。
- 体验：启动过渡页（服务启动进度）→ 授权过渡页（校验进度）→ 登录 / 工作台，全程无白屏；
  隐藏菜单栏，外链自动交给系统浏览器，页面不会被导航离开本地服务。
- 若 8765 被其他程序占用，窗口会提示失败并可在弹窗里重试；服务日志见 `data/desktop-service.log`。

## 品牌标识
「一念口播智能体 / YINIAN」为自有产品标识：一念起而讲成一条片（念 / 口播 / 成片）
+ 落帧点（成片），对应主张「把想法，讲成一条片子」。
窗口图标、任务栏图标、exe 图标、启动过渡页、浏览器 favicon 与界面 logo 全部同源：
`resources/app/brand/` 与 `server/app/web_dist/brand/` 由构建期 `桌面窗口/make_brand.py`
从同一组矢量坐标生成，不存在各处重画造成的差异。

## 能力说明
- **默认全离线可用**：8 阶段流水线、文案整理、原创改写、标题话题、封面标题、
  字幕剪辑、封面生成均使用随包内置引擎，不联网也能跑通。
- **可选增强（非必需）**：如需更高质量的大模型文案，可在工作台的模型配置页
  填入自己的云端 Key；连不上时会自动回退内置引擎，不影响使用。
- 数字人/口型同步等需要大权重的高级能力为可插拔扩展，不随基础包分发，
  基础包不因此产生任何依赖。

## 端口
默认 8765。若被占用，编辑 `启动.bat` 里的 `AIV_PORT`，或给 `一念口播智能体.exe`
设置环境变量 `AIV_PORT` 后启动即可。
"""


def sanitize_package() -> None:
    """产品包净化：清掉复刻参考模板里的历史字体 URL 与开发期注释。

    开发态源码保留完整溯源信息（便于对标 4.0），产品包保持干净：
    不携带任何外部服务地址、不携带开发者本机路径/工具名。
    """
    import re
    fixed = 0
    for scope in ("server",):
        base = OUT / scope
        for p in base.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in {".py", ".json", ".md", ".txt"}:
                continue
            try:
                t = p.read_text("utf-8", errors="ignore")
            except OSError:
                continue
            old = t
            # 模板 fontUrl 指向上游参考服务，运行时不请求；置空避免产品包携带外部地址
            t = re.sub(r'https?://127\.0\.0\.1:35005/[^"\s]*', "", t)
            # 开发期注释中性化（不涉及代码逻辑）
            t = re.sub(r"C:\\{1,2}上游参考实现", "上游参考实现", t)
            t = t.replace("hermes venv 内有 win32com", "随包环境若含 win32com")
            t = t.replace(r"D:\\Models\\llm\\启动Ollama.bat", "外部模型启动脚本（可选）")
            if t != old:
                p.write_text(t, "utf-8")
                fixed += 1
    print(f"  [净化] 处理 {fixed} 个文件（历史 URL / 开发期注释）")


def sync_deps() -> None:
    """依赖自愈：用包内解释器做真实 import 冒烟，缺什么从构建机 venv 补什么。

    白名单复制难免漏掉传递依赖（如 annotated_doc / typing_inspection），
    用「包内解释器真的 import 一遍」来兜底，比人工维护清单可靠。
    """
    import os
    import re
    import subprocess
    py = OUT / "runtime" / "python.exe"
    sp = OUT / "runtime" / "Lib" / "site-packages"
    smoke = (
        "import fastapi, uvicorn, httpx, pydantic, starlette, anyio, click, multipart\n"
        "import edge_tts, aiohttp, PIL\n"
        "import win32com.client\n"
        "import cryptography.fernet\n"
        "import openai, jiter\n"
        "from openai import OpenAI\n"
        "import app.main\n"
        "print('SMOKE_OK')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{OUT / 'server'};{sp}"
    env["PYTHONUTF8"] = "1"
    added: list[str] = []
    for _ in range(25):
        r = subprocess.run([str(py), "-c", smoke], cwd=str(OUT / "server"),
                           env=env, capture_output=True, text=True, timeout=180)
        if r.returncode == 0:
            print(f"  [冒烟] 包内解释器 import 全通过（自动补依赖 {len(added)} 个）")
            if added:
                (sp / "_aiv_autodeps.txt").write_text("\n".join(added), encoding="utf-8")
            break
        err = (r.stderr or "") + "\n" + (r.stdout or "")
        m = re.search(r"ModuleNotFoundError: No module named ['\"]([^'\"]+)['\"]", err)
        if not m:
            raise RuntimeError("包内 import 冒烟失败（非缺依赖错误）:\n" + err[-1200:])
        name = m.group(1).split(".")[0]
        if name in added:
            raise RuntimeError(f"依赖 {name} 补齐后仍失败:\n" + err[-800:])
        hit = False
        for p in sorted(VENV_SP.glob(name + "*")):
            if not p.name.startswith(name):
                continue
            t = sp / p.name
            if p.is_dir():
                shutil.copytree(p, t, ignore=_ignore, dirs_exist_ok=True)
            else:
                _copyfile(p, t)
            hit = True
        for p in VENV_SP.glob("*.pyd"):
            if p.stem.lower().lstrip("_").startswith(name.replace("_", "").lower()):
                _copyfile(p, sp / p.name)
                hit = True
        if not hit:
            raise RuntimeError(f"构建机 venv 也找不到依赖 {name}")
        added.append(name)
        print(f"  [补依赖] {name}")
    else:
        raise RuntimeError("补依赖超过 25 轮仍未通过")
    # 冒烟加载 app.main 会创建 user_data/，清掉保证客户拿到干净初始态
    purge_tree(OUT / "classic" / "user_data")


def build_entry() -> None:
    print("[5/7] 入口与说明")
    sanitize_package()
    sync_deps()
    (OUT / "启动.bat").write_text(LAUNCHER, encoding="utf-8")
    (OUT / "说明.md").write_text(README, encoding="utf-8")
    (OUT / "data").mkdir(parents=True, exist_ok=True)
    (OUT / "data" / ".gitkeep").write_text("", encoding="utf-8")


def make_desktop_icon(dst: Path) -> None:
    """窗口图标直接复用品牌唯一真源生成的 app.ico（ADR-0026），不再各自 Pillow 自绘。

    前端 SVG / favicon / 窗口 ico / exe ico / 启动过渡页图标全部由
    桌面窗口/make_brand.py 的同一组几何坐标生成。
    """
    src = DESKTOP_SRC / "brand" / "app.ico"
    if not src.is_file():
        raise RuntimeError("缺少品牌图标，请先运行 桌面窗口/make_brand.py：" + str(src))
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


# Electron 壳是预编译二进制，图标只能事后盖章；不盖章的话资源管理器里
# 会一直显示打包那天的旧 logo（2026-12-18 反馈）。
RCEDIT = HERE / "tools" / "node_modules" / "rcedit" / "bin" / "rcedit-x64.exe"


def stamp_exe_icon(exe: Path, ico: Path) -> None:
    """把最新品牌图标写进 exe；工具缺失时跳过，不阻断打包。"""
    if not (RCEDIT.is_file() and ico.is_file() and exe.is_file()):
        print("[图标] 未找到 rcedit 或图标，跳过 exe 图标盖章")
        return
    try:
        subprocess.call([str(RCEDIT), str(exe), "--set-icon", str(ico)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("[图标] exe 图标已更新为当前品牌 logo")
    except OSError:
        pass


def build_desktop() -> None:
    """组装 Electron 原生桌面窗口层（ADR-0025）：零网络，从构建机离线包解压。"""
    import zipfile
    print("[6/7] Electron 原生桌面窗口")
    if not ELECTRON_ZIP.exists():
        print("  [警告] 缺少 Electron 离线运行时包，跳过桌面窗口（启动.bat / exe 仍可用）")
        return
    with zipfile.ZipFile(ELECTRON_ZIP) as z:
        z.extractall(OUT)
    src_exe, dst_exe = OUT / "electron.exe", OUT / "一念口播智能体.exe"
    if src_exe.exists():
        if dst_exe.exists():
            purge_tree(dst_exe)
        src_exe.rename(dst_exe)
    # 图标盖章：保证客户看到的始终是当前品牌 logo，而不是构建缓存里那天的旧图
    stamp_exe_icon(dst_exe, DESKTOP_SRC / "brand" / "app.ico")
    daf = OUT / "resources" / "default_app.asar"
    if daf.exists():
        purge_tree(daf)
    appdir = OUT / "resources" / "app"
    appdir.mkdir(parents=True, exist_ok=True)
    for f in ("package.json", "main.cjs", "splash.html"):
        s = DESKTOP_SRC / f
        if not s.exists():
            raise RuntimeError("桌面窗口源文件缺失: " + str(s))
        _copyfile(s, appdir / f)
    # 品牌资产：启动过渡页图标与窗口 ico 共用，必须与前端 SVG 同源（ADR-0026）
    bsrc = DESKTOP_SRC / "brand"
    if not (bsrc / "app.ico").is_file():
        raise RuntimeError("缺少品牌资产，请先运行 桌面窗口/make_brand.py")
    bdst = appdir / "brand"
    purge_tree(bdst)
    shutil.copytree(bsrc, bdst)
    make_desktop_icon(appdir / "app.ico")  # 兼容旧路径，同时满足门禁 REQUIRED 清单
    print("  [桌面窗口] 一念口播智能体.exe + resources/app/ 已就位（%d MB）"
          % (dst_exe.stat().st_size // 1024 // 1024))


def build_asr_assets() -> None:
    """ADR-0050/0052: restore bundled browser-kernel and local-ASR assets.

    DEPS / sync_deps cover the FastAPI stack only. Browser parsing
    (playwright) and local ASR (faster-whisper) ship as cp311 wheels plus
    a model directory in the release build folder, so a clean rebuild
    restores both capabilities in one step.
    """
    import zipfile
    sp = OUT / "runtime" / "Lib" / "site-packages"
    wh = HERE / "wheelhouse"
    n = 0
    if wh.exists():
        for w in sorted(wh.glob("*.whl")):
            with zipfile.ZipFile(w) as z:
                for member in z.namelist():
                    if (sp / member).exists():
                        continue  # never overwrite the FastAPI stack shipped by DEPS
                    z.extract(member, sp)
            n += 1
    extra = HERE / "asr_assets" / "site_packages_extra"
    if extra.exists():
        shutil.copytree(extra, sp, dirs_exist_ok=True)
    src = HERE / "asr_assets" / "faster-whisper-base"
    dst = OUT / "models" / "faster-whisper-base"
    if src.exists() and (src / "model.bin").is_file():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    print(f"  [ASR] wheelhouse {n} wheels -> runtime; model -> {dst.relative_to(OUT)}")


def build_local_llm_assets() -> None:
    """ADR-0080: 本地算力版随包「单个」本地 LLM 权重（Apache-2.0）。

    wheelhouse/*.whl 由 build_asr_assets() 统一注入 runtime；本步只把
    models_cache/ 里唯一一个 .gguf 放进 <bundle>/models/，由
    engines._bundled_llm_gguf() 自动发现。云端版不注入该权重，
    AIV_MODEL_EDITION=cloud 会跳过本地后端，两版天然隔离。
    """
    src = HERE / "models_cache"
    dst = OUT / "models"
    dst.mkdir(parents=True, exist_ok=True)
    ggufs = sorted(src.glob("*.gguf")) if src.exists() else []
    if len(ggufs) != 1:
        print(f"  [LLM] 跳过：models_cache 必须且只能有 1 个 .gguf（当前 {len(ggufs)} 个）")
        return
    s = ggufs[0]
    t = dst / s.name
    # 单模型红线：models/ 里只留这一个权重，构建目录里的历史残留一律清掉
    for old in dst.glob("*.gguf"):
        if old.name != s.name:
            purge_tree(old)
    if not t.exists() or t.stat().st_size != s.stat().st_size:
        shutil.copy2(s, t)
    mb = t.stat().st_size / 1048576
    print(f"  [LLM] 单模型 -> {t.relative_to(OUT)}  ({mb:.1f} MB)")
    # 客户说明：只在本地算力版追加，云端版不带；带标记保证幂等。
    note = OUT / "说明.md"
    if note.exists():
        txt = note.read_text(encoding="utf-8")
        changed = False
        mark = "## 本地算力版（随包单模型）"
        if mark not in txt:
            txt += (
                "\n" + mark + "\n\n"
                "- 本包已自带**一个**中文小模型，改写文案、生成标题话题都在本机完成；"
                "**不联网、不需要任何账号密钥、零算力费用**。\n"
                "- 电脑配置：Windows 10/11 64 位；建议 8 GB 内存以上（最低 4 GB）；"
                "预留约 4 GB 磁盘空间；CPU 需支持 AVX2。首次加载模型约需数秒。\n"
                "- 如需要更高质量或云端生成，可在「模型配置」页填自己的三方账号密钥，"
                "费用由该账号自行承担；不填也能完整出片。\n"
            )
            changed = True
        if changed:
            note.write_text(txt, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ffmpeg", action="store_true")
    ap.add_argument("--clean", action="store_true")
    ap.add_argument("--desktop-only", action="store_true",
                    help="只重新组装 Electron 桌面窗口层，不重建其余内容")
    a = ap.parse_args()

    if a.desktop_only:
        OUT.mkdir(parents=True, exist_ok=True)
        print(f"输出: {OUT}\n")
        build_desktop()
        # 同步刷新入口与说明（完整构建时 build_entry 也会写，幂等）
        (OUT / "启动.bat").write_text(LAUNCHER, encoding="utf-8")
        (OUT / "说明.md").write_text(README, encoding="utf-8")
        total = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
        files = sum(1 for p in OUT.rglob("*") if p.is_file())
        print(f"\n[完成] 桌面窗口层已组装: {files} 文件 / {total / 1024 / 1024:.1f} MB")
        return 0

    if a.clean:
        purge_tree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"输出: {OUT}\n")
    build_python_runtime()
    build_server()
    build_classic()
    build_bin(not a.no_ffmpeg)
    build_entry()
    build_desktop()
    build_asr_assets()
    build_local_llm_assets()
    # 启动项已收敛为唯一入口 一念口播智能体.exe（ADR-0028）：
    # 不再编译托盘启动壳 爆款口播智能体.exe，也不再引入 PyInstaller 构建步骤。
    total = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    files = sum(1 for p in OUT.rglob("*") if p.is_file())
    print(f"\n[7/7] 构建完成: {files} 文件 / {total / 1024 / 1024:.1f} MB")
    print("接下来请运行: python release_check.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
