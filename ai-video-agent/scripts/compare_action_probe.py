# -*- coding: utf-8 -*-
"""对比 4.0 动作泛化开/关两版 mp4，判断是否真的改变了表现力。

指标：
1. 文件大小/时长/帧数是否一致（若逐字节相同 → 后端忽略该参数）
2. 同一时间点两版的像素差异（灰度 MAE，>阈值说明画面不同）
3. 每版自身的「帧间运动量」（相邻采样帧 MAE），衡量动作幅度
4. 人脸/上半身区域的运动量（排除字幕/水印等静态叠加）

用法：python scripts/compare_action_probe.py
产物：data/action_probe/comparison.json + 并排抽帧图
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "action_probe"
FF = r"C:\Users\43594\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-8.1.2-full_build\bin\ffmpeg.EXE"
PROBE = FF.replace("ffmpeg.EXE", "ffprobe.EXE")
TIMES = [1, 4, 8, 12, 16, 19]


def meta(p: Path) -> dict:
    r = subprocess.run(
        [PROBE, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,nb_frames,r_frame_rate,duration",
         "-of", "json", str(p)], capture_output=True, text=True, timeout=60)
    try:
        s = json.loads(r.stdout)["streams"][0]
    except Exception:
        s = {}
    return {"size": p.stat().st_size, **s}


def frame(mp4: Path, t: int, label: str) -> Path:
    out = OUT / f"{label}_t{t}.jpg"
    subprocess.run(
        [FF, "-y", "-ss", str(t), "-i", str(mp4), "-frames:v", "1",
         "-q:v", "2", str(out), "-loglevel", "error"],
        capture_output=True, text=True, timeout=60)
    return out


def mae(a: Path, b: Path, crop: str = "") -> float:
    """两图灰度平均绝对差（0=完全相同，越大差异越大）。"""
    from PIL import Image, ImageChops, ImageStat
    ia = Image.open(a).convert("L")
    ib = Image.open(b).convert("L")
    if ia.size != ib.size:
        ib = ib.resize(ia.size)
    if crop == "upper":
        # 上半身区域（去掉底部），动作/头姿主要在这里
        w, h = ia.size
        ia, ib = ia.crop((0, int(h * 0.15), w, int(h * 0.75))), \
                 ib.crop((0, int(h * 0.15), w, int(h * 0.75)))
    d = ImageChops.difference(ia, ib)
    return round(ImageStat.Stat(d).mean[0], 3)


def main() -> int:
    a, b = OUT / "baseline.mp4", OUT / "enhanced.mp4"
    if not (a.is_file() and b.is_file()):
        print("缺少产物，先跑 probe_action_generalization.py")
        return 2
    ma, mb = meta(a), meta(b)
    print("baseline:", json.dumps(ma, ensure_ascii=False))
    print("enhanced:", json.dumps(mb, ensure_ascii=False))

    import hashlib
    ha = hashlib.sha256(a.read_bytes()).hexdigest()
    hb = hashlib.sha256(b.read_bytes()).hexdigest()
    print("sha256 baseline:", ha[:24], " enhanced:", hb[:24],
          " identical=", ha == hb)

    cross, motion_a, motion_b = [], [], []
    prev_a = prev_b = None
    for t in TIMES:
        fa, fb = frame(a, t, "base"), frame(b, t, "enh")
        if fa.exists() and fb.exists():
            cross.append({"t": t, "mae_full": mae(fa, fb),
                          "mae_upper": mae(fa, fb, "upper")})
        if prev_a and fa.exists():
            motion_a.append({"t": t, "mae_full": mae(prev_a, fa),
                             "mae_upper": mae(prev_a, fa, "upper")})
        if prev_b and fb.exists():
            motion_b.append({"t": t, "mae_full": mae(prev_b, fb),
                             "mae_upper": mae(prev_b, fb, "upper")})
        prev_a, prev_b = fa, fb

    def avg(xs, k):
        v = [x[k] for x in xs]
        return round(sum(v) / len(v), 3) if v else None

    cross_avg = avg(cross, "mae_upper")
    mot_a = avg(motion_a, "mae_upper")
    mot_b = avg(motion_b, "mae_upper")

    # 判据：两版逐字节不同 且 同时间点画面差异显著 → 后端确实改变了生成结果
    verdict = ("后端确实响应了动作泛化参数（两版画面不同）"
               if ha != hb and cross_avg is not None and cross_avg > 2.0
               else "未检测到实质差异：后端可能忽略该参数，或该开关在 sync 服务下无效")

    report = {
        "baseline": ma, "enhanced": mb,
        "identical_bytes": ha == hb,
        "cross_version_diff": cross,
        "cross_version_avg_upper_mae": cross_avg,
        "motion_baseline_avg_upper_mae": mot_a,
        "motion_enhanced_avg_upper_mae": mot_b,
        "motion_delta": (round(mot_b - mot_a, 3)
                         if mot_a is not None and mot_b is not None else None),
        "verdict": verdict}
    (OUT / "comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 结论 ===")
    print("同时间点两版差异(upper MAE):", cross_avg)
    print("基线自身运动量:", mot_a, " 增强版自身运动量:", mot_b,
          " 差值:", report["motion_delta"])
    print(verdict)
    print("REPORT", OUT / "comparison.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
