"""数字人形象素材的无创质检：分辨率 + 首帧亮度，不做伪人脸角度检测。"""
from __future__ import annotations

import json
import subprocess
from io import BytesIO
from pathlib import Path

from adapters.local import engines


def _unavailable() -> dict:
    return {
        "status": "unavailable", "width": None, "height": None,
        "brightness": None, "resolution_ok": None, "lighting_ok": None,
        "face_angle_status": "unavailable", "warnings": [],
    }


def inspect_video(path: str) -> dict:
    """读取视频首帧并给出建议；任何探测失败都返回不可用，不阻断保存。"""
    if not path or not Path(path).is_file():
        return _unavailable()
    try:
        probe = subprocess.run(
            [engines.DEFAULT_FFPROBE, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=15, check=True)
        stream = (json.loads(probe.stdout).get("streams") or [])[0]
        width, height = int(stream["width"]), int(stream["height"])
        frame = subprocess.run(
            [engines.DEFAULT_FFMPEG, "-v", "error", "-i", str(path),
             "-frames:v", "1", "-vf", "scale=160:-2", "-f", "image2pipe",
             "-vcodec", "png", "pipe:1"],
            capture_output=True, timeout=20, check=True)
        from PIL import Image, ImageStat
        with Image.open(BytesIO(frame.stdout)) as im:
            brightness = float(ImageStat.Stat(im.convert("L")).mean[0])
    except Exception:
        return _unavailable()

    resolution_ok = width >= 1080 and height >= 1920
    lighting_ok = 55 <= brightness <= 205
    warnings = []
    if not resolution_ok:
        warnings.append("建议 1080×1920 或更高清的竖屏视频")
    if brightness < 55:
        warnings.append("画面偏暗，请在明亮、均匀光线下重拍")
    elif brightness > 205:
        warnings.append("画面过亮，请减少强光与过曝后重拍")
    return {
        "status": "pass" if resolution_ok and lighting_ok else "warning",
        "width": width, "height": height, "brightness": round(brightness, 1),
        "resolution_ok": resolution_ok, "lighting_ok": lighting_ok,
        "face_angle_status": "unavailable", "warnings": warnings,
    }
