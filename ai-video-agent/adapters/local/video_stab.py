"""牙齿区域时域稳定（后处理调度）。

问题：唇形引擎逐帧独立重建嘴部，牙齿每帧的亮度/轮廓都由模型重新决定，
播放时表现为「牙齿一直在变」，比静止糊更难接受（owner 反馈）。
做法只动牙齿候选像素，不改嘴型：
1) 高亮低饱和像素 = 牙齿候选，限制在画面中下部嘴里，避开衣服/额头高光；
2) 全片取中位亮度做基准，按帧做增益补偿（消除忽明忽暗）；
3) 相邻两帧牙齿位置接近（IoU 门槛）时做加权平滑（抑制形状抖动），
   口型大开大合时自动跳过，避免拖影。
强度 0 关闭，默认 0.45；实现放在 workers/teeth_stab_worker.py，
用本地推理 venv 跑（主后端不装 opencv）。

三条硬规则（多轮返工后固化，改代码前先读）：
1) 引擎内已开 GFPGAN 整脸重建时，后处理**不要**再叠一遍 GFPGAN
   ——双重重建会把五官磨成塑料，标准档曾因此「脸部轮廓不清晰」。
2) 整脸重建必须保护嘴部（椭圆保护罩内不参与混合）——否则 GFPGAN 会
   重建牙齿，出现「牙套感 / 上下牙不分」。
3) 牙齿只做亮度补偿 + 时域平滑，**绝不**做形状重建；形状由唇形引擎
   决定，本地任何形状改写都会让牙齿「像要掉下来」。
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


def _strength() -> float:
    try:
        return max(0.0, min(0.85, float(os.environ.get("AIV_LIPSYNC_TEETH_STAB", "0.45"))))
    except (TypeError, ValueError):
        return 0.45


def _python() -> str:
    """本地推理 venv 的 python（装有 cv2）；取不到就返回空串。"""
    env = os.environ.get("AIV_ENGINE_PYTHON", "").strip()
    if env and Path(env).is_file():
        return env
    try:
        from . import self_lipsync
        cand = self_lipsync._local_python()
        if Path(cand).is_file():
            return cand
    except Exception:
        pass
    return ""


def stabilize(src: str, dst: str, ffmpeg: str) -> bool:
    """返回是否真的处理了；失败一律返回 False，不影响已出片的成片。"""
    strength = _strength()
    if strength <= 0 or not Path(src).is_file():
        return False
    py = _python()
    if not py:
        return False
    worker = Path(__file__).resolve().parent / "workers" / "teeth_stab_worker.py"
    raw = str(Path(dst).with_suffix(".raw.mp4"))
    try:
        r = subprocess.run(
            [py, str(worker), "--src", str(src), "--dst", raw,
             "--strength", str(strength)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=1800, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except (OSError, subprocess.TimeoutExpired):
        return False
    ok = False
    for line in reversed((r.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                ok = bool(json.loads(line).get("ok"))
            except ValueError:
                ok = False
            break
    if not ok or not Path(raw).is_file():
        Path(raw).unlink(missing_ok=True)
        return False
    # 重新合回原音轨：cv2 写出的 mp4 没有声音
    cmd = [ffmpeg, "-y", "-v", "error", "-i", raw, "-i", str(src),
           "-map", "0:v:0", "-map", "1:a:0?", "-c:v", "libx264", "-crf", "18",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-shortest", str(dst)]
    try:
        rr = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=900)
        done = rr.returncode == 0 and Path(dst).is_file()
    except (OSError, subprocess.TimeoutExpired):
        done = False
    finally:
        Path(raw).unlink(missing_ok=True)
    return done
