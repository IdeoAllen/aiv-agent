"""本地模型权重下载执行器（ADR-0138）。

职责：
- 按 ``local_models`` 清单把缺失权重拉到 ``models-local`` 根；
- 后台线程执行，进程内记录进度（总量 / 已下载 / 当前文件 / 状态）；
- 支持断点续传（``.part`` 残留 + HTTP Range），渠道依次兜底；
- 已存在且非空的文件跳过；sha256 非空时做完整性校验。

边界：
- 纯标准库，不强依赖 modelscope SDK；
- 下载失败 / 渠道不可达一律如实上报 ``error``，不伪造就位；
- 权重是否就位由连接器 ``model_installed`` 判定，本模块不做质量验收。
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import local_models

_CHUNK = 1024 * 256
_LOCK = threading.RLock()
_PROGRESS: Dict[str, Dict[str, Any]] = {}

# 状态机：idle → running → done / error
_IDLE = "idle"
_RUNNING = "running"
_DONE = "done"
_ERROR = "error"


def models_root() -> Path:
    """本地权重根目录（唇形 + 克隆 TTS 共用）。

    与 self_lipsync / tts_clone 口径一致：``AIV_MODELS_LOCAL`` 环境变量优先，
    否则包根 ``models-local``。
    """
    env = os.environ.get("AIV_MODELS_LOCAL", "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / "models-local"


def _target_path(model: Dict[str, Any]) -> Path:
    # 本地目录结构与仓库一致：按 remote（仓库内相对文件路径）落点。
    return models_root() / model["remote"]


def _files(kind: str) -> List[Dict[str, Any]]:
    entry = local_models.get(kind)
    if not entry:
        return []
    return list(entry["models"])


def _blank(kind: str) -> Dict[str, Any]:
    files = _files(kind)
    total_mb = round(sum(m["size_mb"] for m in files), 1)
    return {
        "kind": kind,
        "status": _IDLE,
        "total_mb": total_mb,
        "done_mb": 0.0,
        "pct": 0.0,
        "file": "",
        "files_done": 0,
        "files_total": len(files),
        "error": "",
        "updated_at": time.time(),
    }


def status(kind: str) -> Dict[str, Any]:
    """返回某能力的下载进度快照（不触发下载）。"""
    if kind not in local_models.LIST:
        raise ValueError(f"未知模型能力：{kind}")
    with _LOCK:
        return dict(_PROGRESS.get(kind) or _blank(kind))


def start(kind: str) -> Dict[str, Any]:
    """启动后台下载；已在运行则直接返回当前进度，不重复起线程。"""
    if kind not in local_models.LIST:
        raise ValueError(f"未知模型能力：{kind}")
    with _LOCK:
        cur = _PROGRESS.get(kind)
        if cur and cur["status"] == _RUNNING:
            return dict(cur)
        prog = _blank(kind)
        prog["status"] = _RUNNING
        _PROGRESS[kind] = prog
    threading.Thread(target=_run, args=(kind,), daemon=True).start()
    return status(kind)


def _run(kind: str) -> None:
    files = _files(kind)
    done_files = 0
    done_mb = 0.0
    error = ""
    try:
        for model in files:
            dst = _target_path(model)
            dst.parent.mkdir(parents=True, exist_ok=True)
            urls = local_models.download_urls(model)
            _update(kind, file=dst.name, files_done=done_files, done_mb=done_mb)
            try:
                _download_one(urls, dst, model.get("sha256", ""))
            except Exception as e:
                error = f"{dst.name}: {type(e).__name__}: {e}"
                raise
            done_files += 1
            done_mb = round(done_mb + model["size_mb"], 1)
            _update(kind, file=dst.name, files_done=done_files, done_mb=done_mb)
        _finish(kind, _DONE, error="")
    except Exception as e:  # noqa: BLE001 上报到进度态，不抛给线程
        _finish(kind, _ERROR, error=error or f"{type(e).__name__}: {e}")


def _update(kind: str, *, file: str = "", files_done: int = 0,
            done_mb: float = 0.0) -> None:
    with _LOCK:
        prog = _PROGRESS.get(kind)
        if not prog:
            return
        total = prog["total_mb"] or 1.0
        prog.update(file=file, files_done=files_done, done_mb=done_mb,
                    pct=round(min(done_mb / total * 100.0, 100.0), 1),
                    updated_at=time.time())


def _finish(kind: str, status: str, error: str = "") -> None:
    with _LOCK:
        prog = _PROGRESS.get(kind)
        if not prog:
            return
        prog["status"] = status
        prog["error"] = error
        prog["updated_at"] = time.time()
        if status == _DONE:
            prog["pct"] = 100.0


def _download_one(urls: List[str], dst: Path, sha256: str) -> None:
    """从候选渠道下载单个文件，断点续传；全部失败抛最后一个异常。"""
    if dst.exists() and dst.stat().st_size > 0:
        return
    if not urls:
        raise RuntimeError("无可用下载渠道")

    part = dst.parent / (dst.name + ".part")
    last_err: Optional[Exception] = None
    for url in urls:
        try:
            _fetch(url, part)
            if sha256:
                _verify(part, sha256)
            part.replace(dst)
            return
        except Exception as e:  # noqa: BLE001 试下一渠道
            last_err = e
            if part.exists():
                part.unlink(missing_ok=True)
    raise last_err or RuntimeError("下载失败")


def _fetch(url: str, part: Path) -> None:
    """流式下载到 ``part``；已有残留按 Range 续传。"""
    existing = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "aiv-model-downloader/1.0"}
    if existing:
        headers["Range"] = f"bytes={existing}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        code = getattr(resp, "status", 200)
        mode = "ab" if (existing and code == 206) else "wb"
        if mode == "wb":
            existing = 0
        with open(part, mode) as f:
            while True:
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                f.write(chunk)


def _verify(path: Path, sha256: str) -> None:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    if h.hexdigest() != sha256.lower():
        raise RuntimeError("权重校验失败（sha256 不匹配）")
