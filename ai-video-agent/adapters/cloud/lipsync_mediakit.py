"""火山引擎 AI MediaKit 视频口型对齐 云唇形适配器（真对口型）。

原生协议（2026-12 取证，华北·北京）：
  1. 取上传凭证  ``POST /api/v1/tools-sync/request-media-upload-url``
     -> ``result.{file_id, upload_url, upload_headers, method}``
     （``file_id`` 已自带 ``mediakit://`` 前缀，可直接引用）
  2. 直传文件    ``PUT {upload_url}``，**纯二进制流**，必须带返回的
     ``upload_headers`` 全部请求头，**严禁**附带我方 Authorization（否则 401）。
  3. 提交任务    ``POST /api/v1/tools/lip-sync``
     header ``Authorization: Bearer <key>``；
     body ``{video_url, audio_url, enable_video_loop:false}`` -> ``task_id``

     注意：``enable_video_loop=true`` 时 MediaKit 会用「正放→倒放→正放」
     往复循环把短于音频的视频补齐到音频长度，倒放段嘴型与正向音频错位 →
     后半段「假牙感」（与百炼 ``video_extension=true`` 同一类问题）。
     本适配器在本地用**正向循环**把形象视频补齐到 ≥ 音频时长
     （复用 ``lipsync_dashscope._pad_video_to_audio``），再传
     ``enable_video_loop=false``，让官方直出全程与音频对齐。
  4. 轮询       ``GET /api/v1/tasks/{task_id}``，``status=completed`` 取
     ``result.video_url``；``failed`` 抛 ``error.message``。

输入形态与现有数字人链路一致：人物视频 + TTS 配音。形象是静态图时复用
``lipsync_dashscope.normalize_video`` 循环成合规短视频并上采样到 1080×1920
（MediaKit 输出分辨率跟随输入，前置规整让官方直出就是 1080p）。

鉴权：``Authorization: Bearer <MediaKit Key>``。Key 来源对齐既有 BYOK：
  ① ctx.credentials.api_key（provider=mediakit 时） ② env AIV_MEDIAKIT_KEY
  ③ keyring ``api_key.mediakit``。三项都没有 -> 显式抛 CloudError，
由调用方回落下一引擎 / 静态底片，绝不伪造云产物，也绝不拿百炼等别家 Key
去调 MediaKit（跨厂商 Key 必然鉴权失败且会误烧账单）。

纯标准库 urllib，主后端不装重依赖。ffmpeg/ffprobe/探针/规整/正向补齐
复用同包 ``lipsync_dashscope`` 的稳定实现，避免双份逻辑漂移。
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

# 复用百炼适配器里与厂商无关的稳定实现：ffmpeg 路径解析、音视频探针、
# 静图转短视频/低清上采样、正向循环补齐。这些是纯函数，双引擎共用同一套
# 「不倒放」修复，保证假牙根因不会在 MediaKit 上复发。
from .lipsync_dashscope import (  # noqa: E402
    _ffmpeg, _ffprobe, _probe_audio, _probe_video,
    _pad_video_to_audio, normalize_video,
)

PROVIDER = "mediakit"
BASE_DEFAULT = "https://mediakit.cn-beijing.volces.com"
POLL_INTERVAL = float(os.environ.get("AIV_LIPSYNC_POLL_INTERVAL", "5"))


class CloudError(RuntimeError):
    """MediaKit 唇形不可用 / 返回异常；调用方据此显式回落，绝不冒充云产物。"""


def _base() -> str:
    return (os.environ.get("AIV_MEDIAKIT_BASE", "").strip()
            or BASE_DEFAULT).rstrip("/")


def key(ctx: Optional[dict] = None) -> str:
    """Key 优先级：ctx.credentials（provider=mediakit）> env > keyring。

    只接受 provider 明确为 mediakit 的 ctx 凭证，避免调度器注入的别家 Key
    （如百炼）被误用于 MediaKit。
    """
    c = (ctx or {}).get("credentials") or {}
    if str(c.get("provider") or "").lower() == PROVIDER:
        k = str(c.get("api_key") or "").strip()
        if k:
            return k
    env = os.environ.get("AIV_MEDIAKIT_KEY", "").strip()
    if env:
        return env
    try:
        from license import keyring
        return str(keyring.get_api_key(PROVIDER) or "").strip()
    except Exception:
        return ""


# ---------------- HTTP 基础封装 ----------------

def _http_json(url: str, payload: Optional[dict], k: str,
               timeout: int = 240, method: str = "POST") -> dict:
    data = (json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None else None)
    headers = {"Authorization": "Bearer " + k, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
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


# ---------------- 本地上传：取凭证 -> 裸 PUT -> mediakit:// file_id ----------------

def _request_upload_url(k: str) -> Dict[str, Any]:
    d = _http_json(_base() + "/api/v1/tools-sync/request-media-upload-url",
                   {}, k, timeout=60, method="POST")
    if not d.get("success"):
        raise CloudError(f"取上传地址失败: {json.dumps(d, ensure_ascii=False)[:300]}")
    result = d.get("result") or {}
    file_id = str(result.get("file_id") or "").strip()
    upload_url = str(result.get("upload_url") or "").strip()
    if not file_id or not upload_url:
        raise CloudError(f"上传凭证缺失: {json.dumps(d, ensure_ascii=False)[:300]}")
    return {"file_id": file_id, "upload_url": upload_url,
            "upload_headers": result.get("upload_headers") or []}


def _content_type_for(path: str) -> str:
    suf = Path(path).suffix.lower()
    if suf in (".mp4", ".mov"):
        return "video/mp4"
    if suf in (".wav",):
        return "audio/wav"
    if suf in (".mp3",):
        return "audio/mpeg"
    if suf in (".aac",):
        return "audio/aac"
    if suf in (".m4a",):
        return "audio/mp4"
    if suf in (".flac",):
        return "audio/flac"
    return "application/octet-stream"


def _put_upload(upload_url: str, upload_headers: List[Dict[str, str]],
                file_path: str) -> None:
    """纯二进制 PUT，带返回的 upload_headers；不加我方 Authorization（否则 401）。"""
    src = Path(file_path)
    headers: Dict[str, str] = {}
    ctype_set = False
    for h in upload_headers or []:
        hk = str(h.get("key") or "").strip()
        hv = str(h.get("value") or "").strip()
        if not hk:
            continue
        headers[hk] = hv
        if hk.lower() == "content-type":
            ctype_set = True
    if not ctype_set:
        headers["Content-Type"] = _content_type_for(file_path)
    data = src.read_bytes()
    req = urllib.request.Request(upload_url, data=data, headers=headers, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            r.read()
    except urllib.error.HTTPError as e:
        detail = e.read(1000).decode("utf-8", "replace")
        raise CloudError(f"上传 PUT HTTP {e.code}: {detail[:400]}") from e
    except Exception as e:
        raise CloudError(f"上传 PUT 失败: {type(e).__name__}: {str(e)[:200]}") from e


def upload_local(file_path: str, k: str) -> str:
    """本地文件 -> mediakit:// 引用（凭证每次现取，24h 有效）。"""
    if not Path(file_path).is_file():
        raise CloudError(f"待上传文件不存在: {file_path}")
    info = _request_upload_url(k)
    _put_upload(info["upload_url"], info["upload_headers"], file_path)
    file_id = info["file_id"]
    if not file_id.startswith("mediakit://"):
        file_id = "mediakit://" + file_id
    return file_id


# ---------------- 任务提交与轮询 ----------------

def submit(video_url: str, audio_url: str, k: str) -> str:
    # enable_video_loop 恒 false：短视频由本地正向补齐到音频长度，
    # 禁用官方倒放循环，避免后半段嘴型错位（假牙感）。
    payload = {"video_url": video_url, "audio_url": audio_url,
               "enable_video_loop": False}
    d = _http_json(_base() + "/api/v1/tools/lip-sync", payload, k, timeout=120)
    if not d.get("success"):
        raise CloudError(f"提交失败: {json.dumps(d, ensure_ascii=False)[:300]}")
    task_id = str(d.get("task_id") or "").strip()
    if not task_id:
        raise CloudError(f"提交未返回 task_id: {json.dumps(d, ensure_ascii=False)[:300]}")
    return task_id


def poll(task_id: str, k: str, timeout: int = 900) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(POLL_INTERVAL)
        d = _http_json(_base() + "/api/v1/tasks/" + task_id, None, k,
                       timeout=60, method="GET")
        status = str(d.get("status") or "").strip().lower()
        if status == "completed":
            result = d.get("result") or {}
            url = str(result.get("video_url") or "").strip()
            if not url:
                raise CloudError("任务成功但未返回 video_url")
            return {"video_url": url,
                    "duration": float(result.get("duration") or 0)}
        if status == "failed":
            err = d.get("error") or {}
            raise CloudError(f"MediaKit 唇形失败: {err.get('code') or ''} "
                             f"{err.get('message') or ''}")
        # running / 其它中间态 -> 继续轮询
        continue
    raise CloudError(f"MediaKit 唇形轮询超时 {timeout}s")


# ---------------- 高层编排：本地 video+audio -> 成片字节 ----------------

def run(video_path: str, audio_path: str, key_value: str,
        timeout: int = 900, work_dir: Optional[Path] = None) -> Dict[str, Any]:
    """跑 MediaKit 视频口型对齐，下载成片字节并落临时 raw.mp4。

    返回 ``{raw_mp4, video_url, duration, model}``；失败抛 CloudError。
    统一规格（1080x1920 / 30fps / H264+AAC）由调用方 self_lipsync._transcode
    完成，音轨恒用产品自己的 TTS 配音。
    """
    if not key_value:
        raise CloudError("未配置 MediaKit API Key（BYOK，唇形费用自担）")
    if not Path(video_path).is_file():
        raise CloudError(f"形象视频不存在: {video_path}")
    if not Path(audio_path).is_file():
        raise CloudError(f"配音音频不存在: {audio_path}")

    own_dir = work_dir is None
    td = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="aiv-mk-lip-"))
    try:
        # 静图 -> 合规短视频；低清 -> 上采样 1080x1920（输出跟随输入，前置规整）
        norm_video = normalize_video(video_path, audio_path, td)
        # 正向循环补齐到 ≥ 音频时长，再 enable_video_loop=false，避免官方倒放扩展
        a = _probe_audio(audio_path)
        norm_video = _pad_video_to_audio(norm_video, a["duration"], td)
        video_url = upload_local(norm_video, key_value)
        audio_url = upload_local(audio_path, key_value)
        task_id = submit(video_url, audio_url, key_value)
        res = poll(task_id, key_value, timeout=timeout)
        raw_bytes = _download(res["video_url"])
        if len(raw_bytes) < 10_000:
            raise CloudError(f"MediaKit 返回成片过小（{len(raw_bytes)} B）")
        raw = td / "raw.mp4"
        raw.write_bytes(raw_bytes)
        return {"raw_mp4": str(raw), "video_url": res["video_url"],
                "duration": res["duration"], "model": "mediakit-lip-sync",
                "own_dir": own_dir}
    except CloudError:
        raise
    except Exception as e:
        raise CloudError(f"MediaKit 唇形异常: {type(e).__name__}: {e}") from e
