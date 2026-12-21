"""真唇形成片的嘴部 ROI 无创观测：只打标，不阻断、不重试。"""
from __future__ import annotations

import json
import math
import os
import subprocess
from io import BytesIO
from pathlib import Path

from adapters.local import engines


def _unavailable(reason: str) -> dict:
    return {
        "status": "unavailable", "reason": reason, "action": "observe_only",
        "frames_observed": 0, "flags": [],
    }


def parse_roi(value) -> tuple[float, float, float, float]:
    """解析归一化 xywh；ROI 必须完整落在画面内且面积大于零。"""
    parts = value.split(",") if isinstance(value, str) else list(value or [])
    if len(parts) != 4:
        raise ValueError("ROI 必须为 x,y,w,h")
    x, y, w, h = (float(v) for v in parts)
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        raise ValueError("ROI 必须为有限数值")
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > 1 or y + h > 1:
        raise ValueError("ROI 必须位于归一化画面范围内")
    return x, y, w, h


def _crop_roi(png: bytes, roi: tuple[float, float, float, float]):
    import numpy as np
    from PIL import Image
    with Image.open(BytesIO(png)) as im:
        gray = im.convert("L")
        width, height = gray.size
        x, y, w, h = roi
        box = (round(x * width), round(y * height),
               round((x + w) * width), round((y + h) * height))
        return np.asarray(gray.crop(box), dtype=np.float32)


def _sharpness(frame) -> float:
    import numpy as np
    horizontal = np.abs(np.diff(frame, axis=1)).mean() if frame.shape[1] > 1 else 0
    vertical = np.abs(np.diff(frame, axis=0)).mean() if frame.shape[0] > 1 else 0
    return float((horizontal + vertical) / 2)


def inspect_video(path: str, roi=None) -> dict:
    """抽前/中/后三帧计算观测值；所有失败均返回 unavailable，绝不影响出片。"""
    configured = roi if roi is not None else os.environ.get("AIV_MOUTH_ROI", "")
    if not configured:
        return _unavailable("roi_not_configured")
    try:
        normalized = parse_roi(configured)
    except (TypeError, ValueError):
        return _unavailable("invalid_roi")
    if not path or not Path(path).is_file():
        return _unavailable("video_not_found")
    try:
        probe = subprocess.run(
            [engines.DEFAULT_FFPROBE, "-v", "error", "-show_entries",
             "format=duration", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=15, check=True)
        duration = float((json.loads(probe.stdout).get("format") or {})["duration"])
        if not math.isfinite(duration) or duration <= 0:
            return _unavailable("invalid_duration")
        frames = []
        for ratio in (0.1, 0.5, 0.9):
            result = subprocess.run(
                [engines.DEFAULT_FFMPEG, "-v", "error", "-ss",
                 f"{duration * ratio:.3f}", "-i", str(path), "-frames:v", "1",
                 "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
                capture_output=True, timeout=20, check=True)
            frames.append(_crop_roi(result.stdout, normalized))
        if not frames or any(frame.size == 0 for frame in frames):
            return _unavailable("empty_roi")
    except Exception:
        return _unavailable("frame_probe_failed")

    import numpy as np
    brightness = float(np.mean([float(frame.mean()) for frame in frames]))
    sharpness = float(np.mean([_sharpness(frame) for frame in frames]))
    changes = [float(np.abs(frames[i] - frames[i - 1]).mean())
               for i in range(1, len(frames))]
    change = float(np.mean(changes)) if changes else 0.0
    flags = []
    if brightness < 30 or brightness > 230:
        flags.append("brightness_extreme")
    if sharpness < 3:
        flags.append("low_detail")
    if change < 0.25:
        flags.append("low_temporal_change")
    return {
        "status": "observed", "action": "observe_only",
        "roi": [round(v, 6) for v in normalized],
        "frames_observed": len(frames),
        "brightness_mean": round(brightness, 4),
        "sharpness_mean": round(sharpness, 4),
        "frame_change_mean": round(change, 4),
        "flags": flags,
    }
