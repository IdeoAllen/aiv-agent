"""ADR-0081: 两种发行包统一出口。

    python 打包.py local      # 本地大包：桌面壳层 + 随包单模型 + 推理运行库（零 Key 零联网）
    python 打包.py cloud      # 云端服务包：纯服务、不带模型、客户自己配三方服务
    python 打包.py both       # 两个都出

    --rebuild-base            先把公共骨架（runtime/server/classic/bin/入口）重建一遍
    --no-ffmpeg               仅配合 --rebuild-base：骨架不带 ffmpeg（调试用）

两种包共用同一份源码与同一套界面：差异只在随包资产与启动方式，
不存在「两套产品、两套代码」。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

EDITIONS = {
    "local": ("本地大包", HERE / "一念口播智能体_本地算力版",
              "桌面窗口 一念口播智能体.exe + 随包单模型；不联网、零密钥、零算力费用"),
    "cloud": ("云端服务包", HERE / "一念口播智能体_云端服务包",
              "纯服务（无桌面窗口、无模型）；客户自己填三方密钥，费用自担"),
}


def _stop_running() -> None:
    """打包前先关掉正在运行的程序。

    程序开着时文件被占用，复制会跳过或保留旧副本，客户打开的窗口就会是上一版界面。
    只结束本产品自己的桌面窗口与监听 8765 的后端，不动电脑上别的程序。
    """
    devnull = subprocess.DEVNULL
    try:
        subprocess.call(["taskkill", "/F", "/IM", "一念口播智能体.exe"],
                        stdout=devnull, stderr=devnull)
    except OSError:
        pass
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                             errors="ignore").stdout
    except OSError:
        return
    pids = {line.split()[-1] for line in out.splitlines()
            if ":8765" in line and "LISTENING" in line}
    for pid in pids:
        if pid.isdigit():
            subprocess.call(["taskkill", "/F", "/PID", pid],
                            stdout=devnull, stderr=devnull)
    if pids:
        print("[清理] 已关闭仍在运行的一念口播智能体（避免打进旧界面）")


def _rebuild_base(with_ffmpeg: bool) -> int:
    cmd = [sys.executable, str(HERE / "build_release.py")]
    if not with_ffmpeg:
        cmd.append("--no-ffmpeg")
    print("[骨架] 重建公共骨架：", " ".join(Path(c).name for c in cmd[1:]))
    return subprocess.call(cmd, cwd=str(HERE))


def _build(edition: str) -> int:
    if edition == "local":
        import _make_local_edition as mod
    else:
        import build_cloud_edition as mod
    print(f"\n===== 组装 {EDITIONS[edition][0]} =====")
    return mod.main()


def _sync_shell(edition: str) -> None:
    """桌面壳层（main.cjs / splash.html）每次组装都跟源码同步。

    只增量复制骨架时，resources/app 会停在上一版：exe 照样加载旧启动页与旧端口
    逻辑，客户看到「新服务 + 旧外壳」。这里每次强制覆盖，杜绝版本错位。
    """
    dst = EDITIONS[edition][1]
    app = dst / "resources" / "app"
    if not app.is_dir():
        return
    for name in ("main.cjs", "splash.html"):
        src = HERE / "桌面窗口" / name
        if src.is_file():
            (app / name).write_bytes(src.read_bytes())
            print(f"[外壳] 已同步 {name}")


def _summary(path: Path) -> str:
    if not path.is_dir():
        return "（未生成）"
    files = sum(1 for p in path.rglob("*") if p.is_file())
    size = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return f"{files} 文件 / {size / 1048576:.1f} MB"


def main() -> int:
    ap = argparse.ArgumentParser(description="打包：本地大包 / 云端服务包")
    ap.add_argument("edition", nargs="?", default="both",
                    choices=["local", "cloud", "both"])
    ap.add_argument("--rebuild-base", action="store_true")
    ap.add_argument("--no-ffmpeg", action="store_true")
    a = ap.parse_args()

    _stop_running()

    if a.rebuild_base:
        rc = _rebuild_base(not a.no_ffmpeg)
        if rc != 0:
            print("[失败] 骨架重建未通过，终止。")
            return rc

    todo = ["local", "cloud"] if a.edition == "both" else [a.edition]
    for e in todo:
        rc = _build(e)
        if rc != 0:
            print(f"[失败] {EDITIONS[e][0]} 组装未通过（返回 {rc}），终止。")
            return rc
        _sync_shell(e)

    print("\n===== 输出汇总 =====")
    for e in todo:
        name, path, desc = EDITIONS[e]
        print(f"· {name}：{path.name}　{_summary(path)}")
        print(f"  {desc}")
    print("\n下一步：python release_check.py 做发行前校验")
    return 0


if __name__ == "__main__":
    sys.exit(main())
