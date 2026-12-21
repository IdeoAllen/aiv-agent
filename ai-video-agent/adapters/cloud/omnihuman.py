"""即梦 OmniHuman 2.0 云数字人适配器（音频驱动，720P 数字人视频）。

官方协议（2026-11 文档取证，视觉智能开放平台）：
  提交  ``POST https://visual.volcengineapi.com?Action=CVSync2AsyncSubmitTask&Version=2022-08-31``
        body ``{req_key:"realman_avatar_picture_omni20_cvtob",
               binary_data_base64:[图片], audio_url:公网音频, prompt?, enable_watermark}``
        -> ``data.task_id``
  查询  ``POST ...?Action=CVSync2AsyncGetResult&Version=2022-08-31``
        body ``{req_key, task_id}``；``data.status`` 为 processing / in_queue /
        generating / done / not_found / expired；``done`` 且 ``code=10000`` 时取
        ``data.video_url``（1 小时有效）

鉴权：火山引擎 HMAC-SHA256 签名，固定 ``Region=cn-north-1``、``Service=cv``。
AK/SK 来源：环境变量 ``AIV_VOLC_ACCESS_KEY`` / ``AIV_VOLC_SECRET_KEY``，
或加密槽位 ``volc_access_key`` / ``volc_secret_key``（管理员后台保存）。

输入形态：
  * 图片：形象图片直接 base64；形象视频用 ffmpeg 抽首帧转 JPG 后 base64。
  * 音频：接口只接受**公网可访问**的 MP3 URL。本适配器把配音转 MP3 后写入
    ``data/media-public/``，再用 ``AIV_PUBLIC_BASE_URL`` 拼公网地址；
    未配置公网地址时显式抛 CloudError，绝不伪造调用。

计费：官方 0.5 元/秒（生成失败不计费）；实际付费前由 ``cloud_budget`` 预检。
纯标准库 urllib，无新增依赖。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Tuple

PROVIDER = "omnihuman"
MODEL = "omnihuman_2"
REQ_KEY = "realman_avatar_picture_omni_v2"
HOST = "visual.volcengineapi.com"
REGION = "cn-north-1"
SERVICE = "cv"
VERSION = "2022-08-31"
POLL_INTERVAL = float(os.environ.get("AIV_OMNIHUMAN_POLL_INTERVAL", "10"))
MAX_AUDIO_SEC = 300.0
MAX_IMAGE_BYTES = 4_700_000
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


class CloudError(RuntimeError):
    """OmniHuman 不可用 / 返回异常；调用方据此如实失败，绝不冒充成片。"""


# ---------------- 凭证与公网地址 ----------------

def _secret(name: str) -> str:
    try:
        from license import keyring
        return str(keyring.get_secret(name) or "").strip()
    except Exception:
        return ""


def access_key() -> str:
    return (os.environ.get("AIV_VOLC_ACCESS_KEY", "").strip()
            or _secret("volc_access_key"))


def secret_key() -> str:
    return (os.environ.get("AIV_VOLC_SECRET_KEY", "").strip()
            or _secret("volc_secret_key"))


def public_base_url() -> str:
    return (os.environ.get("AIV_PUBLIC_BASE_URL", "").strip()
            or _secret("omnihuman_public_base_url")).rstrip("/")


def tos_config() -> Tuple[str, str]:
    """TOS 桶与区域；为空表示未启用对象存储通道。"""
    bucket = (os.environ.get("AIV_TOS_BUCKET", "").strip()
              or _secret("tos_bucket"))
    region = (os.environ.get("AIV_TOS_REGION", "").strip()
              or _secret("tos_region"))
    return bucket, region


def available() -> Tuple[bool, str]:
    """是否具备真实调用条件；返回 (可用, 缺失原因)。"""
    if not access_key() or not secret_key():
        return False, "缺少火山引擎 AccessKey/SecretKey"
    bucket, region = tos_config()
    if bucket and region:
        return True, ""
    if public_base_url():
        return True, ""
    return False, "缺少音频公网通道：请配置 TOS Bucket/Region 或公网访问地址"


# ---------------- 火山签名 v4 ----------------

def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_query(params: dict) -> str:
    return "&".join(
        f"{urllib.parse.quote(str(k), safe='-_.~')}="
        f"{urllib.parse.quote(str(v), safe='-_.~')}"
        for k, v in sorted(params.items()))


def _sign(ak: str, sk: str, query: dict, body: bytes) -> dict:
    now = datetime.now(timezone.utc)
    x_date = now.strftime("%Y%m%dT%H%M%SZ")
    short_date = x_date[:8]
    body_hash = _sha256_hex(body)
    headers = {
        "content-type": "application/json",
        "host": HOST,
        "x-content-sha256": body_hash,
        "x-date": x_date,
    }
    signed_headers = ";".join(sorted(headers))
    canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
    canonical_request = "\n".join([
        "POST", "/", _canonical_query(query), canonical_headers,
        signed_headers, body_hash])
    scope = f"{short_date}/{REGION}/{SERVICE}/request"
    to_sign = "\n".join([
        "HMAC-SHA256", x_date, scope,
        _sha256_hex(canonical_request.encode("utf-8"))])
    k = hmac.new(sk.encode("utf-8"), short_date.encode("utf-8"),
                 hashlib.sha256).digest()
    k = hmac.new(k, REGION.encode("utf-8"), hashlib.sha256).digest()
    k = hmac.new(k, SERVICE.encode("utf-8"), hashlib.sha256).digest()
    k = hmac.new(k, b"request", hashlib.sha256).digest()
    signature = hmac.new(k, to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "Host": HOST,
        "X-Date": x_date,
        "X-Content-Sha256": body_hash,
        "Authorization": (
            f"HMAC-SHA256 Credential={ak}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"),
    }


def _post(action: str, payload: dict, ak: str, sk: str,
          timeout: int = 120) -> dict:
    query = {"Action": action, "Version": VERSION}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = _sign(ak, sk, query, body)
    url = f"https://{HOST}/?{_canonical_query(query)}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read(1500).decode("utf-8", "replace")
        raise CloudError(f"OmniHuman HTTP {e.code}: {detail[:600]}") from e
    except Exception as e:
        raise CloudError(f"OmniHuman 请求失败: {type(e).__name__}: {str(e)[:300]}") from e
    try:
        data = json.loads(raw.decode("utf-8", "replace")) if raw else {}
    except Exception as e:
        raise CloudError(f"OmniHuman 响应不是 JSON: {raw[:200]!r}") from e
    if int(data.get("code") or 0) != 10000:
        raise CloudError(
            f"OmniHuman 失败 code={data.get('code')} "
            f"message={data.get('message')} request_id={data.get('request_id')}")
    return data


# ---------------- TOS 对象存储（私有桶 + 预签名 URL） ----------------

def _tos_host(bucket: str, region: str) -> str:
    return f"{bucket}.tos-{region}.volces.com"


def _tos_sign_key(sk: str, date: str, region: str) -> bytes:
    k = hmac.new(sk.encode(), date.encode(), hashlib.sha256).digest()
    k = hmac.new(k, region.encode(), hashlib.sha256).digest()
    k = hmac.new(k, b"tos", hashlib.sha256).digest()
    return hmac.new(k, b"request", hashlib.sha256).digest()


def _tos_put(key: str, data: bytes, bucket: str, region: str,
             ak: str, sk: str) -> None:
    host = _tos_host(bucket, region)
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    date = now[:8]
    payload_hash = _sha256_hex(data)
    headers = {"host": host, "x-tos-content-sha256": payload_hash,
               "x-tos-date": now}
    signed = ";".join(sorted(headers))
    canon_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
    canonical = "\n".join(["PUT", "/" + key, "", canon_headers,
                           signed, payload_hash])
    scope = f"{date}/{region}/tos/request"
    to_sign = "\n".join(["TOS4-HMAC-SHA256", now, scope,
                         _sha256_hex(canonical.encode())])
    sig = hmac.new(_tos_sign_key(sk, date, region), to_sign.encode(),
                   hashlib.sha256).hexdigest()
    req = urllib.request.Request(
        f"https://{host}/{key}", data=data, method="PUT",
        headers={"Host": host, "X-Tos-Content-Sha256": payload_hash,
                 "X-Tos-Date": now,
                 "Authorization": (f"TOS4-HMAC-SHA256 Credential={ak}/{scope}, "
                                   f"SignedHeaders={signed}, Signature={sig}")})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            r.read()
    except urllib.error.HTTPError as e:
        detail = e.read(800).decode("utf-8", "replace")
        raise CloudError(f"TOS 上传失败 HTTP {e.code}: {detail[:400]}") from e
    except Exception as e:
        raise CloudError(f"TOS 上传异常: {type(e).__name__}: {str(e)[:200]}") from e


def _tos_presign(key: str, bucket: str, region: str, ak: str, sk: str,
                 expires: int = 7200) -> str:
    host = _tos_host(bucket, region)
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    date = now[:8]
    scope = f"{date}/{region}/tos/request"
    params = {
        "X-Tos-Algorithm": "TOS4-HMAC-SHA256",
        "X-Tos-Credential": f"{ak}/{scope}",
        "X-Tos-Date": now,
        "X-Tos-Expires": str(expires),
        "X-Tos-SignedHeaders": "host",
    }
    query = urllib.parse.urlencode(
        sorted(params.items()), quote_via=urllib.parse.quote)
    canonical = "\n".join(["GET", "/" + key, query, f"host:{host}\n",
                           "host", "UNSIGNED-PAYLOAD"])
    to_sign = "\n".join(["TOS4-HMAC-SHA256", now, scope,
                         _sha256_hex(canonical.encode())])
    sig = hmac.new(_tos_sign_key(sk, date, region), to_sign.encode(),
                   hashlib.sha256).hexdigest()
    return f"https://{host}/{key}?{query}&X-Tos-Signature={sig}"


# ---------------- 媒体准备 ----------------

def _ffmpeg() -> str:
    try:
        from adapters.local import engines
        return engines.DEFAULT_FFMPEG
    except Exception:
        return "ffmpeg"


def _probe_audio(path: str) -> float:
    try:
        from adapters.cloud.lipsync_dashscope import _probe_audio as probe
        return float((probe(path) or {}).get("duration") or 0)
    except Exception:
        return 0.0


def _public_dir() -> Path:
    try:
        from app import config
        root = Path(config.DATA_DIR)
    except Exception:
        root = Path(os.environ.get("AIV_DATA_DIR", "") or "data")
    d = root / "media-public"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _image_base64(video_path: str, work: Path) -> str:
    """形象图片/视频首帧 -> JPG base64；超过 4.7MB 时压缩到宽 1280。"""
    src = Path(video_path)
    if not src.is_file():
        raise CloudError(f"形象素材不存在: {video_path}")
    if src.suffix.lower() in _IMAGE_EXTS:
        img = src
    else:
        img = work / "first_frame.jpg"
        r = subprocess.run(
            [_ffmpeg(), "-y", "-v", "error", "-i", str(src),
             "-frames:v", "1", "-q:v", "3", str(img)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120)
        if r.returncode != 0 or not img.is_file():
            raise CloudError(f"形象视频抽帧失败: {(r.stderr or '')[-300:]}")
    data = img.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        small = work / "first_frame_small.jpg"
        r = subprocess.run(
            [_ffmpeg(), "-y", "-v", "error", "-i", str(img),
             "-vf", "scale='min(1280,iw)':-2", "-q:v", "4", str(small)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120)
        if r.returncode == 0 and small.is_file():
            data = small.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        raise CloudError("形象图片超过 OmniHuman 4.7MB 上限，请更换更小的图片")
    return base64.b64encode(data).decode("ascii")


def _publish_audio(audio_path: str, work: Path) -> str:
    """配音转 MP3 并发布到公网：优先 TOS 私有桶预签名，回退本机公网目录。"""
    bucket, region = tos_config()
    base = public_base_url()
    if not (bucket and region) and not base:
        raise CloudError(
            "缺少音频公网通道：请配置 TOS Bucket/Region 或 AIV_PUBLIC_BASE_URL，"
            "OmniHuman 要求音频为公网可访问 URL，已阻止付费调用")
    duration = _probe_audio(audio_path)
    if duration and duration >= MAX_AUDIO_SEC:
        raise CloudError(
            f"配音时长 {duration:.1f}s 超过 OmniHuman 单次 300s 上限，请分段生成")
    mp3 = work / "audio.mp3"
    r = subprocess.run(
        [_ffmpeg(), "-y", "-v", "error", "-i", str(audio_path),
         "-vn", "-codec:a", "libmp3lame", "-b:a", "128k", str(mp3)],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=300)
    if r.returncode != 0 or not mp3.is_file():
        raise CloudError(f"配音转 MP3 失败: {(r.stderr or '')[-300:]}")
    if bucket and region:
        ak, sk = access_key(), secret_key()
        if not ak or not sk:
            raise CloudError("未配置火山引擎 AccessKey/SecretKey，无法上传 TOS")
        key = f"omnihuman/{uuid.uuid4().hex}.mp3"
        _tos_put(key, mp3.read_bytes(), bucket, region, ak, sk)
        return _tos_presign(key, bucket, region, ak, sk)
    name = f"omnihuman-{uuid.uuid4().hex}.mp3"
    shutil.copyfile(mp3, _public_dir() / name)
    return f"{base}/media-public/{name}"


def _publish_image(video_path: str, work: Path) -> str:
    """形象素材（图片或视频首帧）发布到公网，返回 URL。

    正式接口（CVSubmitTask / req_key=realman_avatar_picture_omni_v2）只接受
    image_url，不再收 base64，所以图片必须走公网通道，与音频同一套 TOS 预签名。
    """
    bucket, region = tos_config()
    base = public_base_url()
    if not (bucket and region) and not base:
        raise CloudError(
            "缺少图片公网通道：请配置 TOS Bucket/Region 或 AIV_PUBLIC_BASE_URL，"
            "OmniHuman 要求图片为公网可访问 URL，已阻止付费调用")
    src = Path(video_path)
    if not src.is_file():
        raise CloudError(f"形象素材不存在: {video_path}")
    if src.suffix.lower() in _IMAGE_EXTS:
        jpg = src
    else:
        jpg = work / "first_frame.jpg"
        r = subprocess.run(
            [_ffmpeg(), "-y", "-v", "error", "-i", str(src),
             "-frames:v", "1", "-q:v", "3", str(jpg)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120)
        if r.returncode != 0 or not jpg.is_file():
            raise CloudError(f"形象视频抽帧失败: {(r.stderr or '')[-300:]}")
    data = jpg.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        small = work / "first_frame_small.jpg"
        r = subprocess.run(
            [_ffmpeg(), "-y", "-v", "error", "-i", str(jpg),
             "-vf", "scale='min(1280,iw)':-2", "-q:v", "4", str(small)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120)
        if r.returncode == 0 and small.is_file():
            data = small.read_bytes()
            jpg = small
    if len(data) > MAX_IMAGE_BYTES:
        raise CloudError("形象图片超过 OmniHuman 5MB 上限，请更换更小的图片")
    if bucket and region:
        ak, sk = access_key(), secret_key()
        if not ak or not sk:
            raise CloudError("未配置火山引擎 AccessKey/SecretKey，无法上传 TOS")
        key = f"omnihuman/{uuid.uuid4().hex}.jpg"
        _tos_put(key, data, bucket, region, ak, sk)
        return _tos_presign(key, bucket, region, ak, sk)
    name = f"omnihuman-{uuid.uuid4().hex}.jpg"
    shutil.copyfile(jpg, _public_dir() / name)
    return f"{base}/media-public/{name}"


# ---------------- 任务提交与轮询 ----------------

def submit(image_url: str, audio_url: str, ak: str, sk: str,
           prompt: str = "") -> str:
    """提交任务（CVSubmitTask）。正式接口只收公网 URL，prompt 不再下传。"""
    payload: dict[str, Any] = {
        "req_key": REQ_KEY,
        "image_url": image_url,
        "audio_url": audio_url,
    }
    data = _post("CVSubmitTask", payload, ak, sk, timeout=120)
    task_id = str((data.get("data") or {}).get("task_id") or "").strip()
    if not task_id:
        raise CloudError(f"OmniHuman 提交未返回 task_id: {json.dumps(data, ensure_ascii=False)[:300]}")
    return task_id


def poll(task_id: str, ak: str, sk: str, timeout: int = 3600) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(POLL_INTERVAL)
        data = _post("CVGetResult",
                     {"req_key": REQ_KEY, "task_id": task_id}, ak, sk,
                     timeout=60)
        body = data.get("data") or {}
        status = str(body.get("status") or "").strip().lower()
        if status == "done":
            url = str(body.get("video_url") or "").strip()
            if not url:
                raise CloudError("OmniHuman 任务完成但未返回 video_url")
            duration = 0.0
            try:
                resp = json.loads(body.get("resp_data") or "{}")
                duration = float((resp.get("video_meta") or {}).get("Duration") or 0)
            except Exception:
                duration = 0.0
            return {"video_url": url, "duration": duration}
        if status in ("not_found", "expired"):
            raise CloudError(f"OmniHuman 任务不可用: status={status} task_id={task_id}")
        continue
    raise CloudError(f"OmniHuman 轮询超时 {timeout}s task_id={task_id}")


def _download(url: str, timeout: int = 300) -> bytes:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:
        raise CloudError(f"下载 OmniHuman 成片失败: {type(e).__name__}: {str(e)[:200]}") from e


# ---------------- 高层编排 ----------------

def run(video_path: str, audio_path: str, prompt: str = "",
        timeout: int = 3600, work_dir: Optional[Path] = None) -> dict:
    """形象素材 + 配音 -> OmniHuman 2.0 成片；失败抛 CloudError。"""
    ak, sk = access_key(), secret_key()
    if not ak or not sk:
        raise CloudError("未配置火山引擎 AccessKey/SecretKey")
    if not Path(audio_path).is_file():
        raise CloudError(f"配音音频不存在: {audio_path}")
    own_dir = work_dir is None
    td = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="aiv-omni-"))
    try:
        audio_url = _publish_audio(audio_path, td)
        image_url = _publish_image(video_path, td)
        task_id = submit(image_url, audio_url, ak, sk, prompt=prompt)
        res = poll(task_id, ak, sk, timeout=timeout)
        raw_bytes = _download(res["video_url"])
        if len(raw_bytes) < 10_000:
            raise CloudError(f"OmniHuman 成片过小（{len(raw_bytes)} B）")
        raw = td / "raw.mp4"
        raw.write_bytes(raw_bytes)
        return {"raw_mp4": str(raw), "video_url": res["video_url"],
                "duration": res["duration"], "model": MODEL, "own_dir": own_dir}
    except CloudError:
        raise
    except Exception as e:
        raise CloudError(f"OmniHuman 异常: {type(e).__name__}: {e}") from e
