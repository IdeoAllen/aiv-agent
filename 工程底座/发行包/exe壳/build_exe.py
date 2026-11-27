# -*- coding: utf-8 -*-
"""
把 launcher.py 编译成发行包根目录的「爆款口播智能体.exe」（原生启动壳）。

用法（用构建机的 hermes venv python 运行）：
    python build_exe.py

要点：
  - exe 只是「壳」：不内嵌业务代码，真正服务由包内 runtime/python.exe 拉起，
    因此 exe 体积小、且不污染零配置包的 Python 依赖。
  - --onefile --windowed：单文件、无控制台黑框。
  - pystray 的 win32 后端必须显式 --collect-all，否则托盘在无源码环境里 import 失败。
  - 内部产物用 ASCII 名 Launcher.exe，最后重命名中文名，规避 PyInstaller 对中文 --name 的潜在编码坑。
  - 所有临时产物放在 exe壳/_build/，构建完自动清理，不进发行包。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "爆款口播智能体"          # 发行包根
WORK = HERE / "_build"
ICON = WORK / "app.ico"
SRC = HERE / "launcher.py"
FINAL = OUT / "爆款口播智能体.exe"


def make_icon() -> Path:
    from PIL import Image, ImageDraw
    WORK.mkdir(parents=True, exist_ok=True)
    # 256x256 深空蓝圆角底 + 白色播放三角 + 一圈亮蓝描边
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, 248, 248), radius=56, fill=(24, 33, 64, 255))
    d.rounded_rectangle((8, 8, 248, 248), radius=56, outline=(59, 130, 246, 255), width=8)
    d.polygon([(104, 76), (104, 180), (192, 128)], fill=(255, 255, 255, 255))
    d.polygon([(104, 76), (104, 180), (192, 128)], outline=(191, 219, 254, 255), width=3)
    img.save(ICON, format="ICO",
             sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("[1/4] 图标生成:", ICON)
    return ICON


def build() -> None:
    if not SRC.is_file():
        raise SystemExit("缺少 launcher.py")
    if not OUT.is_dir():
        raise SystemExit("发行包目录不存在：" + str(OUT))

    icon = make_icon()
    dist = WORK / "dist"
    build_tmp = WORK / "build"
    spec = WORK / "spec"
    for d in (dist, build_tmp, spec):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--onefile", "--windowed",
        "--name", "Launcher",
        "--icon", str(icon),
        "--distpath", str(dist),
        "--workpath", str(build_tmp),
        "--specpath", str(spec),
        "--collect-all", "pystray",
        "--hidden-import", "pystray._win32",
        "--hidden-import", "PIL.Image",
        "--hidden-import", "PIL.ImageDraw",
        "--log-level", "WARN",
        str(SRC),
    ]
    print("[2/4] PyInstaller 编译中（约 30-90s）...")
    r = subprocess.run(cmd, cwd=str(HERE))
    if r.returncode != 0:
        raise SystemExit("PyInstaller 失败，返回码 %s" % r.returncode)

    built = dist / "Launcher.exe"
    if not built.is_file():
        raise SystemExit("未找到编译产物 " + str(built))

    print("[3/4] 拷贝到发行包根并重命名")
    shutil.copy2(built, FINAL)

    # 清理 _build（图标 exe 已内嵌，临时产物不进包）
    shutil.rmtree(WORK, ignore_errors=True)

    size_mb = FINAL.stat().st_size / 1024 / 1024
    print("[4/4] 完成: %s  (%.1f MB)" % (FINAL.name, size_mb))
    print("       exe 与 runtime/ server/ classic/ bin/ 同级，双击即用，无黑框。")


if __name__ == "__main__":
    build()
