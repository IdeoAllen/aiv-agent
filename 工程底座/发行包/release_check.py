# -*- coding: utf-8 -*-
"""发行包零依赖门禁（分级）：确保产品包不绑死在开发者本机。

扫描范围：产品自有代码与配置（server/、classic/、resources/app/、启动.bat、说明.md）。
runtime/ 为随包自带的 Python 标准库与依赖，不参与文本门禁（只校验存在性）。

分级原则：
  HARD（FAIL）—— 开发者本机绝对路径、商业引擎/工具名、本机数据目录。
                  出现即代表产品仍在依赖「我的本地安装」，必须清零。
  WARN（列出）—— 可选 provider 的端口常量 / 历史参考注释。它们默认不生效，
                  不构成运行时依赖，但如实登记、不掩盖。

用法：python release_check.py [--dir <包目录>]
退出码 0 = PASS（HARD 0 项），1 = FAIL。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "一念口播智能体" if (HERE / "一念口播智能体").exists() else HERE / "爆款口播智能体"  # ADR-0085 存量旧名包兼容，重打包后自动切新名

BANNED_HARD = [
    r"C:[\\/]Users[\\/]43594", r"qiboshi", r"hermes", r"KrLongAI", r"MetaHuman-V2",
    r"爆款口播视频智能体数据", r"WorkBuddy", r"Comfy-Desktop", r"ComfyUI-Installs",
    r"Gyan\.FFmpeg", r"AppData[\\/]Local", r"\.workbuddy", r"[D-F]:[\\/]Comfy",
    r"ChengGe-ComfyUI",
]
BANNED_WARN = [r"35005", r"9880", r"11434", r"8188"]
SCAN_SUFFIX = {".py", ".bat", ".json", ".md", ".txt", ".js", ".cjs", ".css", ".html", ".yaml", ".yml"}
# 只认「前面不是字母/数字/下划线/斜杠」的盘符路径，避免把 http:// 的 "p://" 误判为绝对路径
ABS_PATH = re.compile(r"(?<![A-Za-z0-9_/])[A-Za-z]:[\\/][^\s\"']+")
# Windows 系统字体是通用系统资源，不是开发者本机安装，允许保留
SYSTEM_FONT = re.compile(r"C:[\\/]Windows[\\/]Fonts", re.I)

REQUIRED = [
    "启动.bat", "说明.md", "一念口播智能体.exe",
    "resources/app/package.json", "resources/app/main.cjs",
    "resources/app/splash.html", "resources/app/app.ico",
    "runtime/python.exe", "runtime/python311.dll",
    "runtime/Lib/site-packages/fastapi",
    "server/app/main.py", "server/app/config.py", "server/app/legacy.py",
    "server/app/web_dist/index.html",
    "server/adapters/contracts/capability.json",
    "bin/ffmpeg.exe", "bin/ffprobe.exe",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(OUT))
    a = ap.parse_args()
    root = Path(a.dir)
    issues: list[str] = []
    warns: list[str] = []

    print(f"门禁扫描: {root}\n")
    if not root.exists():
        print("[FAIL] 包目录不存在")
        return 1

    print("--- 1. 包结构完整性 ---")
    for rel in REQUIRED:
        ok = (root / rel).exists() or (
            rel == "一念口播智能体.exe" and (root / "叙影.exe").exists())  # ADR-0085 存量旧名包
        print(f"  {'OK  ' if ok else 'MISS'} {rel}")
        if not ok:
            issues.append(f"缺少必需文件: {rel}")

    print("\n--- 2. 本机依赖痕迹（HARD 硬阻断）---")
    scanned = 0
    for scope in ("server", "classic", "resources/app"):
        base = root / scope
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in SCAN_SUFFIX:
                continue
            if "__pycache__" in p.parts:
                continue
            scanned += 1
            txt = p.read_text(encoding="utf-8", errors="ignore")
            rel = str(p.relative_to(root))
            for pat in BANNED_HARD:
                if re.search(pat, txt, re.I):
                    issues.append(f"[{scope}] HARD /{pat}/ : {rel}")
            for pat in BANNED_WARN:
                if re.search(pat, txt, re.I):
                    warns.append(f"[{scope}] 可选服务常量 /{pat}/ : {rel}")
            for m in ABS_PATH.finditer(txt):
                s = m.group(0)
                if SYSTEM_FONT.search(s):
                    continue
                issues.append(f"[{scope}] 绝对路径: {s[:80]} in {rel}")
    for rel in ("启动.bat", "说明.md"):
        p = root / rel
        if p.exists():
            scanned += 1
            txt = p.read_text(encoding="utf-8", errors="ignore")
            for pat in BANNED_HARD:
                if re.search(pat, txt, re.I):
                    issues.append(f"HARD /{pat}/ : {rel}")
            for m in ABS_PATH.finditer(txt):
                issues.append(f"绝对路径: {m.group(0)[:80]} in {rel}")
    print(f"  已扫描 {scanned} 个文本/配置文件；HARD {len(issues)} 项，WARN {len(warns)} 项")

    print("\n--- 3. 启动器零配置校验 ---")
    bat = root / "启动.bat"
    if bat.exists():
        t = bat.read_text(encoding="utf-8", errors="ignore")
        ok = "%~dp0" in t and "runtime\\python.exe" in t
        print(f"  {'OK  ' if ok else 'FAIL'} 包内相对路径 + 自带 Python")
        if not ok:
            issues.append("启动.bat 未满足零配置要求")
        if "python.exe" in t and "%PY%" not in t:
            issues.append("启动.bat 疑似写死了解释器路径")
    # 2026-12-18 归档旧界面：产品包只保留最新前端（暮紫 / 墨青），不再随包经典皮肤
    if (root / "classic").exists():
        print("  FAIL 仍随包携带已归档的 4.0 经典皮肤 classic/")
        issues.append("仍随包携带已归档的经典皮肤 classic/")
    else:
        print("  OK   未携带历史经典皮肤（只保留最新前端）")

    print("\n--- 3b. 启动项唯一性（ADR-0028：仅 一念口播智能体.exe；ADR-0085 兼容存量 叙影.exe）---")
    legacy = root / "爆款口播智能体.exe"
    if legacy.exists():
        print("  FAIL 残留已废弃的托盘启动壳 爆款口播智能体.exe")
        issues.append("启动项未收敛：仍含 爆款口播智能体.exe")
    else:
        print("  OK   无旧托盘启动壳残留")
    rd = root / "说明.md"
    if rd.exists() and "爆款口播智能体.exe" in rd.read_text("utf-8", errors="ignore"):
        print("  FAIL 说明.md 仍宣传旧启动壳")
        issues.append("说明.md 未同步唯一启动项")
    else:
        print("  OK   说明.md 启动项描述已同步")

    print("\n--- 3c. Electron 原生桌面窗口 ---")
    dexe = root / "一念口播智能体.exe"
    if not dexe.exists():
        dexe = root / "叙影.exe"  # ADR-0085 存量旧名包兼容
    if dexe.exists():
        dsz = dexe.stat().st_size / 1024 / 1024
        dok = dsz > 100
        print(f"  {'OK  ' if dok else 'FAIL'} {dexe.name} ({dsz:.1f} MB, Electron 运行时)")
        if not dok:
            issues.append("桌面窗口主程序体积异常")
    else:
        print("  FAIL 缺少 一念口播智能体.exe")
        issues.append("缺少桌面窗口主程序 一念口播智能体.exe")
    mc = root / "resources" / "app" / "main.cjs"
    if mc.exists():
        mt = mc.read_text("utf-8", errors="ignore")
        checks = {
            "单实例锁": "requestSingleInstanceLock" in mt,
            "BrowserWindow": "BrowserWindow" in mt,
            "关窗停服务": "before-quit" in mt and "stopBackend" in mt,
            "外链拦截": "setWindowOpenHandler" in mt,
            "渲染层 sandbox": "sandbox: true" in mt,
            "载入本地服务": "loadURL(BASE" in mt,
            "无托盘/浏览器": "pystray" not in mt and "openDefaultBrowser" not in mt,
        }
        for k, v in checks.items():
            print(f"  {'OK  ' if v else 'FAIL'} {k}")
            if not v:
                issues.append("桌面窗口主进程缺少: " + k)
    else:
        print("  FAIL 缺少 resources/app/main.cjs")
        issues.append("缺少桌面窗口主进程 main.cjs")

    print("\n--- 3d. 品牌标识同源（ADR-0026） ---")
    bdir = root / "resources" / "app" / "brand"
    wbrand = root / "server" / "app" / "web_dist" / "brand"
    for f in ("logo.svg", "favicon.svg", "app-icon.svg", "app.ico"):
        p = bdir / f
        ok = p.is_file() and p.stat().st_size > 100
        print(f"  {'OK  ' if ok else 'FAIL'} resources/app/brand/{f}")
        if not ok:
            issues.append("缺少品牌资产: " + f)
    a, b = bdir / "favicon.svg", bdir / "app-icon.svg"
    if a.is_file() and b.is_file():
        same = a.read_bytes() == b.read_bytes()
        print(f"  {'OK  ' if same else 'FAIL'} favicon 与 app-icon 同源")
        if not same:
            issues.append("favicon 与 app-icon 内容不一致")
    i1, i2 = root / "resources" / "app" / "app.ico", bdir / "app.ico"
    if i1.is_file() and i2.is_file():
        same = i1.read_bytes() == i2.read_bytes()
        print(f"  {'OK  ' if same else 'FAIL'} 窗口图标与品牌 ico 一致")
        if not same:
            issues.append("窗口图标与品牌 ico 不一致")
    for f in ("logo.svg", "favicon.svg"):
        ok = (wbrand / f).is_file()
        print(f"  {'OK  ' if ok else 'FAIL'} web_dist/brand/{f}")
        if not ok:
            issues.append("前端缺少品牌资产: " + f)

    print("\n--- 3e. 本地唇形引擎（仅本地算力版携带）---")
    eng = root / "engine"
    if eng.is_dir():
        # 推理依赖可能落在两种布局：runtime-local/Lib/... （旧）或
        # runtime-local/python/Lib/...（当前 _local_deps() 探测口径），两者都认。
        torch_dir = next((p for p in (
            eng / "runtime-local" / "python" / "Lib" / "site-packages" / "torch",
            eng / "runtime-local" / "Lib" / "site-packages" / "torch") if p.is_dir()), None)
        eng_checks = {
            "推理脚本 run_local_lipsync.py": eng / "src" / "run_local_lipsync.py",
            "推理依赖 torch": torch_dir,
            "权重 musetalkV15": eng / "models-local" / "musetalkV15" / "unet.pth",
            "权重 sd-vae": eng / "models-local" / "sd-vae",
            "权重 whisper": eng / "models-local" / "whisper",
            "权重 face-parse-bisent": eng / "models-local" / "face-parse-bisent" / "79999_iter.pth",
            "模型源码 musetalk": eng / "src" / "MuseTalk-main" / "musetalk",
            "人脸检测器 s3fd": (eng / "src" / "MuseTalk-main" / "musetalk" / "utils"
                             / "face_detection" / "detection" / "sfd" / "s3fd.pth"),
            "主引擎脚本 run_latentsync.py": eng / "src" / "run_latentsync.py",
            "主引擎源码 latentsync": eng / "src" / "LatentSync" / "latentsync",
            "权重 latentsync_unet": eng / "models-local" / "latentsync" / "latentsync_unet.pt",
            "权重 latentsync whisper tiny": (eng / "models-local" / "latentsync"
                                            / "whisper" / "tiny.pt"),
            "增强器 gfpgan 权重": eng / "models-local" / "gfpgan" / "GFPGANv1.4.pth",
            "增强器 gfpgan 代码": eng / "src" / "gfpgan_lite" / "enhancer.py",
            "共用 pysite facexlib": (eng / "runtime-local" / "python" / "Lib"
                                     / "site-packages" / "facexlib"),
        }
        for k, p in eng_checks.items():
            ok = p.exists()
            print(f"  {'OK  ' if ok else 'MISS'} {k}")
            if not ok:
                issues.append("本地唇形引擎缺少: " + k)
    else:
        print("  （未携带 engine/，按云端版处理）")

    print("\n--- 4. 经典皮肤配置 ---")
    cfgp = root / "classic" / "config.json"
    if cfgp.exists():
        cfg = json.loads(cfgp.read_text("utf-8"))
        clean = (not (cfg.get("ollama_url") or "").strip()
                 and not (cfg.get("douyin_download_script") or "").strip()
                 and not (cfg.get("lipsync", {}).get("python") or "").strip()
                 and not (cfg.get("comfyui", {}).get("url") or "").strip())
        print(f"  {'OK  ' if clean else 'FAIL'} 外部服务/本机路径均为空（默认零依赖）")
        if not clean:
            issues.append("classic/config.json 仍含外部服务或本机路径")
        print(f"  ffmpeg = {cfg.get('ffmpeg')}  (包内相对)")

    total = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    files = sum(1 for p in root.rglob("*") if p.is_file())
    print(f"\n--- 5. 包体积: {files} 文件 / {total / 1024 / 1024:.1f} MB ---")

    print("\n" + "=" * 60)
    if issues:
        print(f"门禁: FAIL（HARD {len(issues)} 项）")
        for x in issues[:40]:
            print("  - " + x)
        if len(issues) > 40:
            print(f"  ... 另有 {len(issues) - 40} 项")
        return 1
    print("门禁: PASS —— 零开发者本机路径、零本机安装依赖、零外部服务硬编码")
    if warns:
        print(f"（WARN {len(warns)} 项：可选 provider 常量 / 历史参考注释，默认不生效）")
        for x in warns[:8]:
            print("  · " + x)
        if len(warns) > 8:
            print(f"  · ... 另有 {len(warns) - 8} 项")
    return 0


if __name__ == "__main__":
    sys.exit(main())
