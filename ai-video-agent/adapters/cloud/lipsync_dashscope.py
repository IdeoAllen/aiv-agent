"""阿里百炼 VideoRetalk 云唇形适配器（视频口型替换，真对口型）。

原生协议（开放平台，2026-12 取证，华北2·北京地域）：
  1. 取上传凭证 ``GET /api/v1/uploads?action=getPolicy&model=videoretalk``
     -> ``data.{upload_host, upload_dir, policy, signature, oss_access_key_id,
        x_oss_object_acl, x_oss_forbid_overwrite}``
  2. OSS 直传  ``POST {upload_host}``  multipart（file 为最后一个表单域），
     拼临时地址 ``oss://{upload_dir}/{filename}``（48 小时有效）
  3. 提交任务  ``POST /api/v1/services/aigc/image2video/video-synthesis``
     header ``X-DashScope-Async: enable``、``X-DashScope-OssResourceResolve: enable``；
     body ``{model:"videoretalk", input:{video_url, audio_url},
     parameters:{video_extension:false}}`` -> ``output.task_id``

     注意：``video_extension=true`` 时百炼会用「正放+倒放交替循环」把短于音频的
     视频补齐到音频长度，倒放段嘴型与正向音频错位 → 后半段「假牙感」。本适配器
     在本地用正向循环把形象视频补齐到 ≥ 音频时长（``_pad_video_to_audio``），再
     传 ``video_extension=false``，让官方直出全程与音频对齐。
  4. 轮询      ``GET /api/v1/tasks/{task_id}``，``SUCCEEDED`` 取 ``output.video_url``；
     ``FAILED`` 抛 ``output.message``。

输入形态与现有数字人链路一致：人物视频 + TTS 配音。若所选形象是静态图
（png/jpg/bmp/webp），先用包内 ffmpeg 把静帧循环成 ≥2s、1080x1920、30fps 的
合规短视频再上传（VideoRetalk 仅接受 mp4/avi/mov，2s~120s，15~60fps）。

鉴权：``Authorization: Bearer <key>``。Key 来源对齐既有 BYOK：
  ① ctx.credentials.api_key  ② keyring ``api_key.dashscope``
  ③ keyring ``service.lipsync.key``（唇形服务槽位兜底）
三项都没有 -> 显式抛 CloudError，由调用方回落静态底片，绝不伪造云产物。

纯标准库 urllib，主后端不装重依赖。
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

PROVIDER = "dashscope"
BASE_DEFAULT = "https://dashscope.aliyuncs.com"
MODEL = "videoretalk"
# 轮询参数：百炼并发 1、RPS 1，间隔不宜过短
POLL_INTERVAL = float(os.environ.get("AIV_LIPSYNC_POLL_INTERVAL", "5"))
# 图片静帧兜底循环时长（秒），VideoRetalk 视频下限 2s
STILL_CLIP_SEC = float(os.environ.get("AIV_LIPSYNC_STILL_SEC", "3"))


class CloudError(RuntimeError):
    """百炼唇形不可用 / 返回异常；调用方据此显式回落，绝不冒充云产物。"""


def _base() -> str:
    return (os.environ.get("AIV_LIPSYNC_URL", "").strip()
            or os.environ.get("AIV_DASHSCOPE_BASE", "").strip()
            or BASE_DEFAULT).rstrip("/")


def _ffmpeg() -> str:
    try:
        from adapters.local import engines
        return engines.DEFAULT_FFMPEG
    except Exception:
        return "ffmpeg"


def _ffprobe() -> str:
    try:
        from adapters.local import engines
        return engines.DEFAULT_FFPROBE
    except Exception:
        return "ffprobe"


def _probe_video(video: str) -> Dict[str, Any]:
    """读宽高 / 帧率 / 时长；失败返回空 dict（交云侧判定，不阻断主链路）。"""
    import json as _json
    r = subprocess.run(
        [_ffprobe(), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate",
         "-show_entries", "format=duration", "-of", "json", video],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    try:
        d = _json.loads(r.stdout or "{}")
        s = (d.get("streams") or [{}])[0]
        fps = str(s.get("r_frame_rate") or "0/1")
        num, _, den = fps.partition("/")
        fps = float(num) / float(den or 1)
        return {"width": int(s.get("width") or 0), "height": int(s.get("height") or 0),
                "fps": round(fps, 2), "duration": float(d.get("format", {}).get("duration") or 0)}
    except Exception:
        return {}


def _probe_audio(audio: str) -> Dict[str, Any]:
    import json as _json
    r = subprocess.run(
        [_ffprobe(), "-v", "error", "-show_entries", "format=duration,size",
         "-of", "json", audio],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    try:
        d = _json.loads(r.stdout or "{}").get("format") or {}
        return {"duration": float(d.get("duration") or 0),
                "size": int(d.get("size") or Path(audio).stat().st_size)}
    except Exception:
        return {"duration": 0.0, "size": Path(audio).stat().st_size}


def _check_input(video: str, audio: str) -> None:
    """提交前本地预检百炼输入限制，不合规显式抛 CloudError（避免云侧 400 难排查）。

    视频：mp4/avi/mov，2s~120s，15~60fps；音频：wav/mp3/aac，2s~120s，≤30MB。
    分辨率短边 <640 不在此拦截：由 normalize_video 适配器内上采样到 1080×1920。
    预检读不到的项交云侧判定，不额外阻断。
    """
    v = _probe_video(video)
    if v:
        if v["duration"] and not (2 <= v["duration"] <= 120):
            raise CloudError(f"形象视频时长 {v['duration']}s 不在百炼 2~120s 区间：{Path(video).name}")
        if v["fps"] and not (15 <= v["fps"] <= 60):
            raise CloudError(f"形象视频帧率 {v['fps']}fps 不在百炼 15~60fps 区间：{Path(video).name}")
    a = _probe_audio(audio)
    if a["duration"] and not (2 <= a["duration"] <= 120):
        raise CloudError(f"配音音频时长 {a['duration']}s 不在百炼 2~120s 区间：{Path(audio).name}")
    if a["size"] > 30 * 1024 * 1024:
        raise CloudError(f"配音音频 {a['size']} 字节超过百炼 30MB 上限：{Path(audio).name}")


def key(ctx: Optional[dict] = None) -> str:
    """Key 优先级：credentials > keyring.api_key.dashscope > keyring service.lipsync.key。"""
    c = (ctx or {}).get("credentials") or {}
    k = str(c.get("api_key") or "").strip()
    if k:
        return k
    try:
        from license import keyring
        k = str(keyring.get_api_key(PROVIDER) or "").strip()
        if k:
            return k
        svc = keyring.get_service(keyring.SVC_LIPSYNC) or {}
        return str(svc.get("key") or "").strip()
    except Exception:
        return ""


# ---------------- HTTP 基础封装 ----------------

def _http_json(url: str, payload: Optional[dict], key: str,
               timeout: int = 240, method: str = "POST",
               extra_headers: Optional[Dict[str, str]] = None) -> dict:
    data = (json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None else None)
    headers = {"Authorization": "Bearer " + key, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read(1200).decode("utf-8", "replace")
        raise CloudError(f"HTTP {e.code}: {detail[:500]}") from e
    except Exception as e:
        raise CloudError(f"{type(e).__name__}: {str(e)[:300]}") from e
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception as e:
        raise CloudError(f"响应不是 JSON: {raw[:200]!r}") from e


def _download(url: str, timeout: int = 180) -> bytes:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:
        raise CloudError(f"下载唇形成片失败: {type(e).__name__}: {str(e)[:200]}") from e


# ---------------- 临时存储：取凭证 -> OSS 直传 -> oss:// URL ----------------

def _get_policy(k: str) -> Dict[str, Any]:
    q = f"/api/v1/uploads?action=getPolicy&model={MODEL}"
    d = _http_json(_base() + q, None, k, timeout=60, method="GET")
    data = d.get("data") or {}
    if not data.get("upload_host") or not data.get("upload_dir"):
        raise CloudError(f"上传凭证缺失: {json.dumps(d, ensure_ascii=False)[:300]}")
    return data


def _oss_upload(policy: Dict[str, Any], file_path: str, k: str) -> str:
    """multipart 直传 OSS，返回 ``oss://<key>``。file 必须是最后一个表单域。"""
    src = Path(file_path)
    boundary = "----aivdashscope"
    fields = {
        "OSSAccessKeyId": str(policy.get("oss_access_key_id") or ""),
        "policy": str(policy.get("policy") or ""),
        "Signature": str(policy.get("signature") or ""),
        "x-oss-object-acl": str(policy.get("x_oss_object_acl") or ""),
        "x-oss-forbid-overwrite": str(policy.get("x_oss_forbid_overwrite") or ""),
        "success_action_status": "200",
    }
    key = f"{policy['upload_dir']}/{src.name}"
    fields["key"] = key
    body = b""
    for name, val in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                 f"{val}\r\n").encode("utf-8")
    ctype = "application/octet-stream"
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
             f"filename=\"{src.name}\"\r\nContent-Type: {ctype}\r\n\r\n").encode("utf-8")
    body += src.read_bytes() + b"\r\n"
    body += f"--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        policy["upload_host"], data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            r.read()
    except urllib.error.HTTPError as e:
        detail = e.read(1000).decode("utf-8", "replace")
        raise CloudError(f"OSS 直传 HTTP {e.code}: {detail[:400]}") from e
    except Exception as e:
        raise CloudError(f"OSS 直传失败: {type(e).__name__}: {str(e)[:200]}") from e
    return "oss://" + key


def upload_local(file_path: str, k: str) -> str:
    """本地文件 -> 临时 oss:// URL（凭证每次现取，过期自动重取）。"""
    if not Path(file_path).is_file():
        raise CloudError(f"待上传文件不存在: {file_path}")
    policy = _get_policy(k)
    return _oss_upload(policy, file_path, k)


# ---------------- 图片 -> 合规短视频（VideoRetalk 仅接受视频输入） ----------------

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def _is_image(path: str) -> bool:
    return Path(path).suffix.lower() in _IMAGE_EXTS


def _upscale_video(video: str, work_dir: Path) -> str:
    """低清视频上采样到 1080×1920（短边 ≥640），不拉伸、黑边兜底。

    百炼 VideoRetalk 边长下限 640；源素材 544×960 等低清若直接提交会被
    预检拦截回落底片。这里在适配器内规整到 1080×1920 / 30fps / H264，
    再上传云侧 —— 让官方直出就是 1080p，避免「官方 720p → 本地再放大」的软化。
    lanczos 放大 + 补边，避免画幅变形。
    """
    out = work_dir / "avatar_up.mp4"
    cmd = [_ffmpeg(), "-y", "-v", "error", "-i", video,
           "-vf", ("scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,"
                   "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,fps=30"),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
           "-pix_fmt", "yuv420p", "-an", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    if r.returncode != 0 or not out.is_file():
        raise CloudError(f"低清视频上采样失败: {(r.stderr or '')[-300:]}")
    return str(out)


def normalize_video(video_path: str, audio_path: str, work_dir: Path) -> str:
    """形象是静图时循环成 ≥2s 的合规 mp4；低清视频上采样到 1080×1920；已是合规视频原样返回。"""
    if _is_image(video_path):
        clip = work_dir / "avatar_clip.mp4"
        cmd = [_ffmpeg(), "-y", "-v", "error", "-loop", "1", "-i", video_path,
               "-t", f"{STILL_CLIP_SEC:.3f}", "-r", "30",
               "-vf", ("scale=1080:1920:force_original_aspect_ratio=increase,"
                       "crop=1080:1920,fps=30"),
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(clip)]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
        if r.returncode != 0 or not clip.is_file():
            raise CloudError(f"静图转短视频失败: {(r.stderr or '')[-300:]}")
        return str(clip)
    v = _probe_video(video_path)
    short = min(v.get("width", 0), v.get("height", 0))
    if short and short < 640:
        return _upscale_video(video_path, work_dir)
    return video_path


def _pad_video_to_audio(video: str, audio_dur: float, work_dir: Path) -> str:
    """形象视频短于音频时，**正向循环**补齐到音频长度（不倒放）。

    百炼 ``video_extension=true`` 会用「正放+倒放交替循环」把短视频补到音频长，
    倒放段嘴型与正向音频错位 → 后半段「假牙感」。这里本地正向循环到音频长度，
    再传 ``video_extension=false``，让官方直出全程与音频对齐。

    优先 ``-c copy`` 零重编码秒级完成；失败回落 veryfast 重编码。输出恒去音轨
    （音轨由产品自己的 TTS 配音在 _transcode 阶段注入）。百炼视频上限 120s，
    补齐目标封顶 119.5s 留余量。
    """
    if audio_dur <= 0:
        return video
    v = _probe_video(video)
    v_dur = v.get("duration") or 0
    if v_dur <= 0 or v_dur >= audio_dur + 0.3:
        return video
    target = min(audio_dur + 0.5, 119.5)
    out = work_dir / "avatar_pad.mp4"
    cmd = [_ffmpeg(), "-y", "-v", "error", "-stream_loop", "-1", "-i", video,
           "-t", f"{target:.3f}", "-c", "copy", "-an", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    if r.returncode != 0 or not out.is_file():
        cmd = [_ffmpeg(), "-y", "-v", "error", "-stream_loop", "-1", "-i", video,
               "-t", f"{target:.3f}", "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "18", "-pix_fmt", "yuv420p", "-an", str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
        if r.returncode != 0 or not out.is_file():
            raise CloudError(f"形象视频正向循环补齐失败: {(r.stderr or '')[-300:]}")
    return str(out)


# ---------------- 任务提交与轮询 ----------------

def submit(video_url: str, audio_url: str, k: str,
           video_extension: bool = False) -> str:
    payload = {
        "model": MODEL,
        "input": {"video_url": video_url, "audio_url": audio_url},
        "parameters": {"video_extension": bool(video_extension)},
    }
    extra = {"X-DashScope-Async": "enable",
             "X-DashScope-OssResourceResolve": "enable"}
    d = _http_json(_base() + "/api/v1/services/aigc/image2video/video-synthesis",
                    payload, k, timeout=120, extra_headers=extra)
    task_id = str((d.get("output") or {}).get("task_id") or "").strip()
    if not task_id:
        raise CloudError(f"提交未返回 task_id: {json.dumps(d, ensure_ascii=False)[:300]}")
    return task_id


def poll(task_id: str, k: str, timeout: int = 900) -> Dict[str, Any]:
    t0 = time.time()
    done = {"SUCCEEDED", "FAILED", "UNKNOWN"}
    while time.time() - t0 < timeout:
        time.sleep(POLL_INTERVAL)
        d = _http_json(_base() + "/api/v1/tasks/" + task_id, None, k,
                       timeout=60, method="GET")
        out = d.get("output") or {}
        status = str(out.get("task_status") or "").strip().upper()
        if status == "SUCCEEDED":
            url = str(out.get("video_url") or "").strip()
            if not url:
                raise CloudError("任务成功但未返回 video_url")
            return {"video_url": url,
                    "duration": float((d.get("usage") or {}).get("video_duration") or 0)}
        if status == "FAILED":
            raise CloudError(f"百炼唇形失败: {out.get('code') or ''} "
                             f"{out.get('message') or ''}")
        if status not in done:
            continue
    raise CloudError(f"百炼唇形轮询超时 {timeout}s")


# ---------------- 高层编排：本地 video+audio -> 成片字节 ----------------

def run(video_path: str, audio_path: str, key_value: str,
        timeout: int = 900, work_dir: Optional[Path] = None) -> Dict[str, Any]:
    """跑百炼 VideoRetalk，下载成片字节并落临时 raw.mp4。

    返回 ``{raw_mp4, video_url, duration, model}``；失败抛 CloudError。
    统一规格（1080x1920 / 30fps / H264+AAC）由调用方 self_lipsync._transcode 完成，
    音轨恒用产品自己的 TTS 配音。
    """
    if not key_value:
        raise CloudError("未配置百炼 API Key（BYOK，唇形费用自担）")
    if not Path(video_path).is_file():
        raise CloudError(f"形象视频不存在: {video_path}")
    if not Path(audio_path).is_file():
        raise CloudError(f"配音音频不存在: {audio_path}")
    _check_input(video_path, audio_path)

    own_dir = work_dir is None
    td = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="aiv-ds-lip-"))
    try:
        norm_video = normalize_video(video_path, audio_path, td)
        # 正向循环补齐到 ≥ 音频时长，再 video_extension=false，避免百炼倒放扩展
        # 导致后半段嘴型错位（假牙感）。详见 _pad_video_to_audio 文档。
        a = _probe_audio(audio_path)
        norm_video = _pad_video_to_audio(norm_video, a["duration"], td)
        video_url = upload_local(norm_video, key_value)
        audio_url = upload_local(audio_path, key_value)
        task_id = submit(video_url, audio_url, key_value)
        res = poll(task_id, key_value, timeout=timeout)
        raw_bytes = _download(res["video_url"])
        if len(raw_bytes) < 10_000:
            raise CloudError(f"百炼返回成片过小（{len(raw_bytes)} B）")
        raw = td / "raw.mp4"
        raw.write_bytes(raw_bytes)
        return {"raw_mp4": str(raw), "video_url": res["video_url"],
                "duration": res["duration"], "model": MODEL,
                "own_dir": own_dir}
    except CloudError:
        raise
    except Exception as e:
        raise CloudError(f"百炼唇形异常: {type(e).__name__}: {e}") from e
