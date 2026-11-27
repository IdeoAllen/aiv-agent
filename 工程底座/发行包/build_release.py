# -*- coding: utf-8 -*-
"""零配置独立发行包构建器（开发机工具，不随包分发）。

产出 工程底座/发行包/爆款口播智能体/ —— 整目录拷给客户，双击「启动.bat」即用。
客户机器不需要：Python、ffmpeg、Ollama、Node、商业引擎、任何环境变量配置。

包结构：
  启动.bat          零配置入口（全部 %~dp0 相对，无绝对路径）
  runtime/          自带 CPython 3.11 + 精简 site-packages
  server/           工程版 FastAPI（app/ 含 web_dist、adapters/、license/）
  classic/          经典 4.0 皮肤（app.py、config.json、static/、assets/、core/）
  bin/              自带 ffmpeg.exe / ffprobe.exe
  data/             运行期数据（空目录，首次启动自动建表）

用法：
  python build_release.py              # 完整构建（含 ffmpeg）
  python build_release.py --no-ffmpeg  # 跳过 484MB ffmpeg（调试用）
  python build_release.py --clean      # 先清空输出目录

注意：下面的 PY_HOME / VENV_SP / FFMPEG_BIN 是**构建机**路径，只在本脚本里使用，
      绝不会写进产品包；产品包内所有路径均为包内相对路径（由 release_check.py 强制校验）。
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                       # 5.8 项目根
OUT = HERE / "爆款口播智能体"
AIV = ROOT / "ai-video-agent"
CLONE = ROOT / "AIAgent-clone"

# ---- 仅构建时使用 ----
PY_HOME = Path(r"C:\Users\43594\AppData\Roaming\uv\python\cpython-3.11-windows-x86_64-none")
VENV_SP = Path(r"C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Lib\site-packages")
FFMPEG_BIN = Path(r"C:\Users\43594\AppData\Local\Microsoft\WinGet\Packages"
                  r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
                  r"\ffmpeg-8.1.2-full_build\bin")

# 产品运行必需的最小第三方依赖（版本已在开发机验证）
DEPS = [
    "fastapi", "starlette", "pydantic", "pydantic_core", "annotated_types",
    "typing_extensions", "anyio", "sniffio", "h11", "httpx", "httpcore",
    "certifi", "idna", "click", "uvicorn", "multipart", "python_multipart",
    "edge_tts", "aiohttp", "aiosignal", "frozenlist", "multidict", "yarl",
    "attrs", "charset_normalizer", "websockets", "watchfiles", "dotenv",
]

# 不进产品包：运行期数据、可选高级能力（ComfyUI/口型同步/IndexTTS 大权重）、
# 开发期文档与示例字幕、构建产物。经典 app.py 不 import core/，排除后不影响启动。
SKIP_NAMES = {"__pycache__", ".pytest_cache", ".git", "node_modules", "user_data",
              "data", "backup", "tts", "lipsync", "models", "dist", "build",
              "core", "subtitles", "README.md", "tests", "docs", "preview"}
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
    sp = rt / "Lib" / "site-packages"
    if sp.exists():
        shutil.rmtree(sp, ignore_errors=True)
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
    for d in ("app", "adapters", "license", "migrations"):
        _copytree(AIV / d, srv / d)
    # static_media 是产品自带素材库（封面模板/字体/示例形象/画中画/BGM），
    # 前端通过 /media 挂载直接读取，必须全量携带；上面的「排除大媒体」只针对运行期数据。
    sm_src = AIV / "app" / "static_media"
    sm_dst = srv / "app" / "static_media"
    if sm_src.exists():
        shutil.copytree(sm_src, sm_dst, dirs_exist_ok=True,
                        ignore=lambda _dp, ns: {n for n in ns
                                                if n == "__pycache__" or n == "subtitles"})
        n = sum(1 for p in sm_dst.rglob("*") if p.is_file())
        print(f"  [素材库] static_media/ 全量携带 -> {n} 文件")
    # 明确排除运行期数据，保证客户拿到的是干净初始态
    for junk in (srv / "data", srv / "app" / "data"):
        if junk.exists():
            shutil.rmtree(junk, ignore_errors=True)


def build_classic() -> None:
    print("[3/7] 经典 4.0 皮肤")
    cl = OUT / "classic"
    cl.mkdir(parents=True, exist_ok=True)
    for f in ("app.py", "config.json"):
        if (CLONE / f).exists():
            _copyfile(CLONE / f, cl / f)
    # core/ 是可口型同步/ComfyUI 的可选探测模块，会扫描本机盘符，且 app.py 不依赖它：
    # 不进产品包，基础包保持零本机扫描。
    for d in ("static", "assets"):
        _copytree(CLONE / d, cl / d)
    # 包内相对：ffmpeg 位于包根 bin/，classic 在其下一级
    import json
    cfg = json.loads((cl / "config.json").read_text("utf-8"))
    cfg["ffmpeg"] = "../bin/ffmpeg.exe"
    cfg["ffprobe"] = "../bin/ffprobe.exe"
    cfg["douyin_download_script"] = ""
    cfg["comfyui"]["url"] = ""
    cfg["lipsync"]["python"] = ""
    cfg["lipsync"]["models"] = ""
    (cl / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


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
title 爆款口播智能体 - 零配置版
setlocal
rem 全部路径基于本包目录，客户机器无需安装任何东西
set "PKG=%~dp0"
set "PY=%PKG%runtime\\python.exe"
set "PYTHONPATH=%PKG%server;%PKG%classic;%PKG%runtime\\Lib\\site-packages"
set "AIV_PORT=8765"
set "AIV_LEGACY_DIR=%PKG%classic"
set "AIV_DATA_DIR=%PKG%data"
set "PYTHONUTF8=1"
if not exist "%PY%" (
  echo [错误] 缺少自带运行时 runtime\\python.exe，请重新解压完整安装包。
  pause & exit /b 1
)
if not exist "%PKG%data" mkdir "%PKG%data"
cd /d "%PKG%server"
echo ==========================================================
echo   爆款口播智能体 已启动
echo   工程版:  http://127.0.0.1:%AIV_PORT%/
echo   经典版:  http://127.0.0.1:%AIV_PORT%/classic/
echo   关闭本窗口即停止服务
echo ==========================================================
"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port %AIV_PORT%
echo.
pause
endlocal
"""

README = """# 爆款口播智能体 · 零配置独立版

## 直接用
1. 解压后**保持目录结构完整**（不要只拷 exe，exe 依赖同级 runtime/ server/ 等目录）。
2. **推荐**：双击 `爆款口播智能体.exe` —— 无黑框、自动起服务、自动打开界面，
   右下角托盘图标右键可「打开工程版 / 打开经典版 / 查看日志 / 退出并停止服务」。
3. 备用入口：双击 `启动.bat`（命令行窗口方式，关闭窗口即停止服务）。
4. 浏览器打开 http://127.0.0.1:8765/ （工程版，6 主题）
   或 http://127.0.0.1:8765/classic/ （经典 4.0 皮肤，免登录）。

工程版登录：`review_v9` / `ReviewV9!2026`

**不需要**安装 Python、ffmpeg、Ollama、Node 或任何商业软件；
**不需要**配置环境变量；**不读写**包外任何目录。所有数据都在本包 `data/` 下，
卸载时直接删掉整个目录即可。

## 包内有什么
| 目录 | 内容 |
|---|---|
| `爆款口播智能体.exe` | 原生启动壳（单文件，无黑框，托盘退出即停服务） |
| `runtime/` | 自带 CPython 3.11 与最小运行依赖 |
| `server/` | 工程版服务端 + 已构建前端 `app/web_dist/` |
| `classic/` | 经典 4.0 皮肤（页面 / 素材 / 字体） |
| `bin/` | 自带 ffmpeg / ffprobe |
| `data/` | 运行期项目数据（首次启动自动创建） |

## 能力说明
- **默认全离线可用**：8 阶段流水线、文案整理、原创改写、标题话题、封面标题、
  字幕剪辑、封面生成均使用随包内置引擎，不联网也能跑通。
- **可选增强（非必需）**：如需更高质量的大模型文案，可在 `classic/config.json`
  填 `ollama_url` / `ollama_model`；连不上时会自动回退内置引擎，不影响使用。
- 数字人/口型同步等需要大权重的高级能力为可插拔扩展，不随基础包分发，
  基础包不因此产生任何依赖。

## 端口
默认 8765。若被占用，编辑 `启动.bat` 里的 `AIV_PORT` 即可。
"""


def sanitize_package() -> None:
    """产品包净化：清掉复刻参考模板里的历史字体 URL 与开发期注释。

    开发态源码保留完整溯源信息（便于对标 4.0），产品包保持干净：
    不携带任何外部服务地址、不携带开发者本机路径/工具名。
    """
    import re
    fixed = 0
    for scope in ("server", "classic"):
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
    classic = OUT / "classic" / "app.py"
    smoke = (
        "import fastapi, uvicorn, httpx, pydantic, starlette, anyio, click, multipart\n"
        "import edge_tts, aiohttp, PIL\n"
        "import app.main\n"
        "import importlib.util\n"
        f"spec = importlib.util.spec_from_file_location('_aiv_classic', r'{classic}')\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "print('SMOKE_OK')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{OUT / 'server'};{OUT / 'classic'};{sp}"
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
    # 冒烟加载 classic/app.py 会创建 user_data/，清掉保证客户拿到干净初始态
    junk = OUT / "classic" / "user_data"
    if junk.exists():
        shutil.rmtree(junk, ignore_errors=True)


def build_entry() -> None:
    print("[5/7] 入口与说明")
    sanitize_package()
    sync_deps()
    (OUT / "启动.bat").write_text(LAUNCHER, encoding="utf-8")
    (OUT / "说明.md").write_text(README, encoding="utf-8")
    (OUT / "data").mkdir(parents=True, exist_ok=True)
    (OUT / "data" / ".gitkeep").write_text("", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ffmpeg", action="store_true")
    ap.add_argument("--clean", action="store_true")
    a = ap.parse_args()
    if a.clean and OUT.exists():
        shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"输出: {OUT}\n")
    build_python_runtime()
    build_server()
    build_classic()
    build_bin(not a.no_ffmpeg)
    build_entry()
    # 原生 exe 启动壳（PyInstaller 只在构建机使用，产物为包根单个 exe）
    try:
        import subprocess as _sp
        _r = _sp.run([sys.executable, str(HERE / "exe壳" / "build_exe.py")],
                     cwd=str(HERE / "exe壳"))
        if _r.returncode != 0:
            print("  [警告] exe 启动壳编译失败（不影响零配置包，启动.bat 仍可用）")
    except Exception as _e:
        print("  [警告] exe 启动壳跳过:", _e)
    total = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    files = sum(1 for p in OUT.rglob("*") if p.is_file())
    print(f"\n[7/7] 构建完成: {files} 文件 / {total / 1024 / 1024:.1f} MB")
    print("接下来请运行: python release_check.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
