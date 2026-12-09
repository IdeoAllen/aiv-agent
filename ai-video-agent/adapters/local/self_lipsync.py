"""数字人真唇形 · 可插拔 provider（ADR-0124 · 2026-12-06 终极目标落地）。

产品不预设、不硬编码任何地址 / 端口 / 权重路径 —— 客户按自己机器能力二选一，
两条通道都产出与本地 photo 成片**同规格**（1080x1920 / 30fps / H264+AAC）的真唇形：

  1) comfy（客户自部署开源权重服务）：地址由 AIV_LIPSYNC_URL 或存量
     AIV_SELF_LIPSYNC_URL 指定，沿用 ComfyUI 兼容协议。参考实现技术、非调用
     复刻对象程序；服务装在哪、权重放哪全由客户决定。
  2) api（客户自费云 API）：标准 REST 契约 + Bearer Key，跑不动大模型的机器
     也能取得相同效果，费用自担。地址 / Key 由 AIV_LIPSYNC_URL / AIV_LIPSYNC_KEY
     配置，产品不绑定任何厂商。

零配置（三个变量都没设）→ enabled()=False → avatar.py 静默跳过、回落 photo
静态底片，任何机器双击整包都能出片。外网只发生在客户显式配置了云 API 之后。

对外接口与 ADR-0122 P1 逐字一致（enabled / online / run / last_error / fps /
batch_size / timeout_sec / base_url），avatar.py 读取方式不变；零新增字段 / 表 / 面板。
任一环节失败抛 RuntimeError，由 avatar.py 捕获回落，绝不卡死。

标准云 API 契约（api 模式，厂商按此实现即可接入）：
  POST {url}/v1/lipsync            Bearer {key}
    {"video_b64":..., "audio_b64":..., "job_tag":..., "fps":25}
    200 {"video_b64":...} 或 {"video_url":...}        同步直返
    202 {"job_id":...}                                异步
  GET  {url}/v1/lipsync/{job_id}   → {"status":"succeeded","video_b64"/"video_url":...}
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import core_modules as _cm

_last_error: str = ""


def last_error() -> str:
    return _last_error


def _set_err(msg: str) -> None:
    global _last_error
    _last_error = str(msg)[:800]


# ---------------- 配置解析（零硬编码地址） ----------------

def _url() -> str:
    """新变量优先；兼容存量 AIV_SELF_LIPSYNC_URL（客户旧配置零改动）。"""
    return (os.environ.get("AIV_LIPSYNC_URL", "").strip()
            or os.environ.get("AIV_SELF_LIPSYNC_URL", "").strip()).rstrip("/")


def _key() -> str:
    return os.environ.get("AIV_LIPSYNC_KEY", "").strip()


def provider() -> str:
    """''（不启用）| 'comfy' | 'api'。

    AIV_LIPSYNC_PROVIDER 显式指定；未指定时新变量默认标准云 API 契约、
    存量旧变量默认 comfy 兼容协议。AIV_LIPSYNC_PROVIDER=off 可显式关闭。
    """
    if not _url():
        return ""
    p = os.environ.get("AIV_LIPSYNC_PROVIDER", "").strip().lower()
    if p == "off":
        return ""
    if p in ("comfy", "api"):
        return p
    return "api" if os.environ.get("AIV_LIPSYNC_URL", "").strip() else "comfy"


def enabled() -> bool:
    """显式配置才启用；零配置客户包永远返回 False。"""
    return provider() != ""


def base_url() -> str:
    return _url()


def fps() -> int:
    try:
        return max(1, int(os.environ.get("AIV_SELF_LIPSYNC_FPS", "25")))
    except ValueError:
        return 25


def batch_size() -> int:
    try:
        return max(1, int(os.environ.get("AIV_SELF_LIPSYNC_BATCH", "8")))
    except ValueError:
        return 8


def timeout_sec() -> int:
    try:
        return max(60, int(os.environ.get("AIV_SELF_LIPSYNC_TIMEOUT", "900")))
    except ValueError:
        return 900


def _headers() -> Dict[str, str]:
    h: Dict[str, str] = {}
    if provider() == "api" and _key():
        h["Authorization"] = "Bearer " + _key()
    return h


def _http(url: str, payload: Optional[dict] = None,
          timeout: float = 10.0, raw: bool = False,
          headers: Optional[Dict[str, str]] = None) -> Any:
    body = (json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None else None)
    h = dict(headers or {})
    if body is not None:
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(
        url, data=body, headers=h,
        method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    if raw:
        return data
    return json.loads(data.decode("utf-8", "replace")) if data else {}


def online(timeout: float = 2.0) -> bool:
    """只读探活。comfy 探 /system_stats；api 不强制厂商提供探活端点
    （提交时校验即可，避免为接一个云厂商多加一条硬契约）。
    """
    p = provider()
    if not p:
        return False
    if p != "comfy":
        return bool(_url())
    try:
        d = _http(base_url() + "/system_stats", timeout=timeout,
                  headers=_headers())
        return bool(d.get("system"))
    except Exception as e:
        _set_err(f"真唇形服务探活失败：{e}")
        return False


# ---------------- 通用产物处理 ----------------

def _duration_of(mp4: str, ffmpeg: str) -> float:
    r = subprocess.run([ffmpeg, "-i", mp4, "-f", "null", "-"],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    m = re.search(r"time=(\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _transcode(src: str, audio: str, out_mp4: str, ffmpeg: str) -> None:
    """把任意通道产物统一成产品既有成片规格：1080x1920 / 30fps / H264+AAC，
    音轨恒用产品自己的 TTS 配音 → 与 photo 兜底产物在 editor/cover 环节无差别。
    """
    cmd = [ffmpeg, "-y", "-v", "error",
           "-i", src, "-i", audio,
           "-map", "0:v:0", "-map", "1:a:0",
           "-vf", ("scale=1080:1920:force_original_aspect_ratio=increase,"
                   "crop=1080:1920,fps=30"),
           "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "160k", "-shortest", out_mp4]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    if r.returncode != 0 or not Path(out_mp4).is_file():
        raise RuntimeError(f"ffmpeg 统一规格失败：{(r.stderr or '')[-500:]}")


# ---------------- 通道 A：客户自部署开源权重（ComfyUI 兼容协议） ----------------

def _submit(video: str, audio: str, job_tag: str) -> str:
    prompt = {
        "1": {"class_type": "MuseTalkRun",
              "inputs": {"video_path": video, "audio_path": audio,
                         "bbox_shift": 0, "batch_size": batch_size()}},
        "2": {"class_type": "SaveImage",
              "inputs": {"images": ["1", 0],
                         "filename_prefix": f"aiv_self_{job_tag}"}},
    }
    d = _http(base_url() + "/prompt", {"prompt": prompt}, timeout=30.0,
              headers=_headers())
    if d.get("error") or d.get("node_errors"):
        raise RuntimeError("提交失败：" + json.dumps(d, ensure_ascii=False)[:600])
    pid = d.get("prompt_id")
    if not pid:
        raise RuntimeError("提交未返回 prompt_id")
    return str(pid)


def _wait(pid: str, timeout: int) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(3)
        try:
            hist = _http(base_url() + "/history/" + urllib.parse.quote(pid),
                         timeout=15.0, headers=_headers())
        except Exception:
            continue
        if pid not in hist:
            continue
        rec = hist[pid] or {}
        st = rec.get("status") or {}
        if st.get("completed"):
            return rec
        if st.get("status_str") == "error":
            msgs = [str(m[1].get("message", ""))[:400]
                    for m in st.get("messages", [])
                    if isinstance(m, list) and len(m) > 1 and isinstance(m[1], dict)]
            raise RuntimeError("推理出错：" + " | ".join(msgs)[:600])
    raise RuntimeError(f"推理超时 {timeout}s")


def _frames_from_history(rec: Dict[str, Any]) -> List[dict]:
    out: List[dict] = []
    for node in (rec.get("outputs") or {}).values():
        for im in (node.get("images") or []):
            if isinstance(im, dict) and im.get("filename"):
                out.append(im)
    return out


def _download_frames(images: List[dict], frame_dir: Path) -> int:
    def _order(im: dict) -> int:
        m = re.search(r"(\d+)", str(im.get("filename", "")))
        return int(m.group(1)) if m else 0

    images = sorted(images, key=_order)
    frame_dir.mkdir(parents=True, exist_ok=True)
    for i, im in enumerate(images, 1):
        q = urllib.parse.urlencode({
            "filename": im.get("filename", ""),
            "subfolder": im.get("subfolder", ""),
            "type": im.get("type", "output")})
        data = _http(base_url() + "/view?" + q, timeout=30.0, raw=True,
                     headers=_headers())
        if not data or len(data) < 100:
            raise RuntimeError(f"帧下载异常：{im.get('filename')}")
        (frame_dir / f"{i:06d}.png").write_bytes(data)
    return len(images)


def _run_comfy(video: str, audio: str, out_mp4: str,
               ffmpeg: str, tag: str, contract: Dict[str, Any]) -> Dict[str, Any]:
    if not online():
        raise RuntimeError(
            f"自部署推理服务未就绪（{base_url()}）：{last_error() or '无响应'}")
    pid = _submit(video, audio, tag)
    rec = _wait(pid, timeout_sec())
    images = _frames_from_history(rec)
    if not images:
        raise RuntimeError("推理完成但未返回任何帧（SaveImage 输出为空）")
    import tempfile
    with tempfile.TemporaryDirectory(prefix="aiv-selflipsync-") as td:
        frame_dir = Path(td) / "frames"
        n = _download_frames(images, frame_dir)
        raw = str(Path(td) / "raw.mp4")
        cmd = [ffmpeg, "-y", "-v", "error",
               "-framerate", str(fps()), "-i", str(frame_dir / "%06d.png"),
               "-i", audio,
               "-vf", ("scale=1080:1920:force_original_aspect_ratio=increase,"
                       "crop=1080:1920,fps=30"),
               "-c:v", "libx264", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "160k", "-shortest", raw]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"ffmpeg 合成失败：{(r.stderr or '')[-500:]}")
        _transcode(raw, audio, out_mp4, ffmpeg)
    return {"frames": n, "engine": "self/自有开源权重真唇形（客户自部署服务）",
            "contract": contract}


# ---------------- 通道 B：客户自费云 API（标准 REST 契约） ----------------

def _poll_api(job_id: str) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout_sec():
        time.sleep(2)
        try:
            d = _http(base_url() + "/v1/lipsync/" + urllib.parse.quote(job_id),
                      timeout=20.0, headers=_headers())
        except Exception:
            continue
        st = str(d.get("status", "")).lower()
        if d.get("video_b64") or d.get("video_url"):
            return d
        if st in ("succeeded", "done", "completed", "success"):
            return d
        if st in ("failed", "error", "cancelled"):
            raise RuntimeError(f"云端推理失败：{str(d.get('error', ''))[:300]}")
    raise RuntimeError(f"云端推理超时 {timeout_sec()}s")


def _run_api(video: str, audio: str, out_mp4: str,
             ffmpeg: str, tag: str, contract: Dict[str, Any]) -> Dict[str, Any]:
    if not _key():
        raise RuntimeError("云 API 未配置 AIV_LIPSYNC_KEY（费用自担，Key 由客户提供）")
    payload = {
        "video_b64": base64.b64encode(Path(video).read_bytes()).decode("ascii"),
        "audio_b64": base64.b64encode(Path(audio).read_bytes()).decode("ascii"),
        "job_tag": tag, "fps": fps(),
        # 4.0 同款数字人契约（LipSyncPro 同类）：类型 / 形象名 / 表现力开关 / 批大小
        "type": contract["type"],
        "meta_human_name": contract["meta_human_name"],
        "use_super_resolution": contract["use_super_resolution"],
        "use_action_generalization": contract["use_action_generalization"],
        "batch_size": contract["batch_size"],
        "template_info": contract["template_info"],
    }
    d = _http(base_url() + "/v1/lipsync", payload,
              timeout=min(180, timeout_sec()), headers=_headers())
    if d.get("job_id") and not (d.get("video_b64") or d.get("video_url")):
        d = _poll_api(str(d["job_id"]))
    raw_bytes: Optional[bytes] = None
    if d.get("video_b64"):
        try:
            raw_bytes = base64.b64decode(str(d["video_b64"]))
        except Exception as e:
            raise RuntimeError(f"云 API 返回 video_b64 非法：{e}")
    elif d.get("video_url"):
        u = str(d["video_url"])
        if u.startswith("/"):
            u = base_url() + u
        raw_bytes = _http(u, timeout=180, raw=True, headers=_headers())
    if not raw_bytes or len(raw_bytes) < 5000:
        raise RuntimeError("云 API 未返回有效成片（无 video_b64 / video_url）")
    import tempfile
    with tempfile.TemporaryDirectory(prefix="aiv-cloudlipsync-") as td:
        raw = Path(td) / "raw.mp4"
        raw.write_bytes(raw_bytes)
        _transcode(str(raw), audio, out_mp4, ffmpeg)
    return {"frames": 0, "engine": "cloud/自费云 API 真唇形（效果对齐·费用自担）"}


# ---------------- 统一入口（对外签名不变） ----------------

def run(*, video_path: str, audio_path: str, out_mp4: str,
        ffmpeg: str, job_tag: str = "",
        lip_type: str = "sync", use_super_resolution: bool = False,
        use_action_generalization: bool = False, batch_size: Optional[int] = None,
        meta_human_name: str = "", template_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """真唇形合成，返回与 _photo_composite 同形的 info dict。

    出站表现力字段按 4.0 同款契约（LipSyncPro 同类）组装：``type / audio_file /
    meta_human_name / use_super_resolution / use_action_generalization /
    batch_size / template_info``，先经 ``core_modules`` 校验再发送。

    失败一律抛 RuntimeError，由 avatar.py 捕获后回落静态底片（绝不卡死）。
    """
    global _last_error
    _last_error = ""
    p = provider()
    if not p:
        raise RuntimeError("真唇形未启用（未配置 AIV_LIPSYNC_URL / AIV_SELF_LIPSYNC_URL）")
    if not Path(video_path).is_file():
        raise RuntimeError(f"形象视频不存在：{video_path}")
    if not Path(audio_path).is_file():
        raise RuntimeError(f"配音音频不存在：{audio_path}")

    # 4.0 同款契约：形象名缺省回退形象视频文件名；批大小未显式指定时走适配器环境默认。
    name = (meta_human_name or "").strip() or Path(video_path).stem
    contract = _cm.build_lipsync_payload(
        audio_file=Path(audio_path).name, meta_human_name=name,
        lip_type=lip_type, use_super_resolution=use_super_resolution,
        use_action_generalization=use_action_generalization,
        batch_size=batch_size if batch_size is not None else batch_size(),
        template_info=template_info)
    _cm.validate_lipsync_payload(contract)

    tag = re.sub(r"[^A-Za-z0-9_-]", "", job_tag or "")[:24] or str(int(time.time()))
    t0 = time.time()
    try:
        if p == "comfy":
            info = _run_comfy(video_path, audio_path, out_mp4, ffmpeg, tag, contract)
        else:
            info = _run_api(video_path, audio_path, out_mp4, ffmpeg, tag, contract)
    except Exception as e:
        _set_err(e)
        # 对外契约：失败一律抛 RuntimeError，由 avatar.py 捕获后回落 photo 静态
        # 底片，绝不把 urllib / ffmpeg 等底层异常泄漏到编排层，也绝不卡死。
        if isinstance(e, RuntimeError):
            raise
        raise RuntimeError(f"真唇形通道异常：{type(e).__name__}: {e}") from e

    size = Path(out_mp4).stat().st_size
    if size < 10_000:
        raise RuntimeError(f"成片异常小（{size} B）")
    return {"engine": info["engine"],
            "frames": info.get("frames", 0),
            "network": p == "api",
            "duration": round(_duration_of(out_mp4, ffmpeg), 1),
            "elapsed_sec": round(time.time() - t0, 1),
            "expressivity": contract}
