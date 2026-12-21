"""牙齿时域稳定 worker（在本地推理 venv 里跑，那里有 cv2）。

主后端不装 opencv：video_stab.stabilize() 以子进程方式调用本脚本。
输入 --src/--dst/--strength，输出无声 mp4（音轨由调用方用 ffmpeg 合回）。
"""
from __future__ import annotations

import argparse
import json

import cv2
import numpy as np


def mask_of(frame: np.ndarray) -> np.ndarray:
    h, w = frame.shape[:2]
    m = np.zeros((h, w), np.uint8)
    y1, y2 = int(h * 0.34), int(h * 0.58)
    x1, x2 = int(w * 0.28), int(w * 0.72)
    hsv = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
    k = cv2.inRange(hsv, (0, 0, 178), (180, 62, 255))
    k = cv2.morphologyEx(k, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    k = cv2.morphologyEx(k, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    m[y1:y2, x1:x2] = k
    return m


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    ap.add_argument("--strength", type=float, default=0.45)
    a = ap.parse_args()

    cap = cv2.VideoCapture(a.src)
    if not cap.isOpened():
        print(json.dumps({"ok": False, "error": "无法打开源视频"}))
        return 1
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    frames, means = [], []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
        mk = mask_of(f)
        means.append(float(f[mk > 0].mean()) if int((mk > 0).sum()) > 400 else np.nan)
    cap.release()
    if not frames:
        print(json.dumps({"ok": False, "error": "无帧"}))
        return 1

    valid = [m for m in means if not np.isnan(m)]
    base = float(np.median(valid)) if valid else 0.0
    s = max(0.0, min(0.85, float(a.strength)))
    writer = cv2.VideoWriter(a.dst, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    prev = prev_mk = None
    for f, mean in zip(frames, means):
        if base > 0 and not np.isnan(mean):
            mk = mask_of(f)
            soft = cv2.GaussianBlur(mk, (0, 0), 3).astype(np.float32) / 255.0
            gain = float(np.clip(base / max(mean, 1.0), 1 - s * 0.25, 1 + s * 0.25))
            f = np.clip(f.astype(np.float32) * (1 + (gain - 1) * soft[..., None]),
                        0, 255).astype(np.uint8)
            if prev is not None and prev_mk is not None:
                inter = int(np.logical_and(mk > 0, prev_mk > 0).sum())
                union = int(np.logical_or(mk > 0, prev_mk > 0).sum()) or 1
                if inter / union > 0.30 and int(mk.sum()) > 800:
                    al = s * 0.9
                    f = np.clip(f.astype(np.float32) * (1 - al * soft[..., None])
                                + prev.astype(np.float32) * (al * soft[..., None]),
                                0, 255).astype(np.uint8)
            prev_mk = mk
        writer.write(f)
        prev = f.copy()
    writer.release()
    print(json.dumps({"ok": True, "frames": len(frames), "base": round(base, 1),
                      "lo": round(min(valid), 1) if valid else 0,
                      "hi": round(max(valid), 1) if valid else 0}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
