"""服务基址发现与状态快照（ADR-0137 · 选项 A）。

解析优先级（只读、零网络写入）：

1. 环境变量显式覆盖：``AIV_AUDIO_SERVICE_URL`` / ``AIV_VIDEO_SERVICE_URL``；
2. 包内 ``capabilities/logs/services.json``（本地版随包服务进程登记的端口）；
3. 空串（未启用）。

状态快照聚合对应连接器的 ``enabled / provider / online / last_error / base_url``，
``degraded`` 与连接器启用态严格一致：未启用即降级，绝不伪造在线。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from .. import local_models

# 服务种类 → 连接器模块名（惰性导入，避免循环依赖）
_CONNECTORS: Dict[str, str] = {
    "audio": "tts_clone",
    "video": "self_lipsync",
}

# 服务种类 → 本地模型清单 key（ADR-0138）
_MODEL_KEY: Dict[str, str] = {
    "audio": "tts",
    "video": "lipsync",
}

# 环境变量覆盖键
_ENV_KEY: Dict[str, str] = {
    "audio": "AIV_AUDIO_SERVICE_URL",
    "video": "AIV_VIDEO_SERVICE_URL",
}

# services.json 内端口字段名
_JSON_PORT_KEY: Dict[str, str] = {
    "audio": "audio_port",
    "video": "video_port",
}


def _repo_root() -> Path:
    """定位产品根目录：向上找含 ``app/main.py`` 或 ``adapters/local`` 的目录。

    同时兼容源码树（``ai-video-agent/``）与发行包（``server/``）两种布局。
    """
    here = Path(__file__).resolve()
    for parent in (here, *here.parents):
        if (parent / "app" / "main.py").is_file():
            return parent
        if (parent / "adapters" / "local").is_dir():
            return parent
    return here.parents[2]


def services_json_path() -> Optional[Path]:
    """返回包内服务登记 json；不存在返回 None。"""
    root = _repo_root()
    candidates = [
        root / "capabilities" / "logs" / "services.json",
        root / "server" / "capabilities" / "logs" / "services.json",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _read_services_json() -> Dict[str, Any]:
    p = services_json_path()
    if not p:
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def service_base(kind: str) -> str:
    """解析某服务的基址（去掉尾部斜杠）；未配置返回空串。"""
    env_key = _ENV_KEY[kind]
    base = os.environ.get(env_key, "").strip()
    if base:
        return base.rstrip("/")
    data = _read_services_json()
    port = data.get(_JSON_PORT_KEY[kind])
    if port:
        return f"http://127.0.0.1:{port}"
    return ""


def _connector(kind: str):
    from .. import tts_clone, self_lipsync  # noqa: PLC0415
    return {"audio": tts_clone, "video": self_lipsync}[kind]


def snapshot(kind: str) -> Dict[str, Any]:
    """某服务的状态快照，字段与 ``core_modules`` 渠道口径一致。

    - ``enabled``：连接器是否被显式配置启用；
    - ``provider``：'' / local / api（唇形为 comfy / api / dashscope）；
    - ``online``：只读探活结果；
    - ``last_error``：最近一次错误；
    - ``base_url``：解析出的服务基址；
    - ``degraded``：未启用即降级（由编排层回落本地兜底，如实标注）。
    """
    if kind not in _CONNECTORS:
        raise ValueError(f"未知服务种类：{kind}")
    try:
        mod = _connector(kind)
        enabled = bool(mod.enabled())
        provider = mod.provider()
        online = bool(mod.online()) if enabled else False
        last_error = mod.last_error()
        base = mod.base_url() or service_base(kind)
        # ADR-0138：本地引擎就位 / 权重下载状态 / 质量门控（只读，不触发推理）
        local_ready = bool(getattr(mod, "local_ready", lambda: False)())
        model_installed = bool(getattr(mod, "model_installed", lambda: False)())
        lm = local_models.summary(_MODEL_KEY.get(kind, ""))
        return {
            "kind": kind,
            "enabled": enabled,
            "provider": provider,
            "online": online,
            "last_error": last_error,
            "base_url": base,
            "degraded": not enabled,
            "local_ready": local_ready,
            "model_installed": model_installed,
            "download_required": not model_installed,
            "size_mb": lm.get("model_size_mb", 0),
            "quality_gate": lm.get("quality_gate", ""),
            "gate_note": lm.get("gate_note", ""),
            "runtime_venv": lm.get("runtime_venv", ""),
            "runtime_installer": lm.get("runtime_installer", ""),
        }
    except Exception as e:  # 连接器缺失 / 导入异常不阻断状态报告
        return {
            "kind": kind,
            "enabled": False,
            "provider": "",
            "online": False,
            "last_error": f"{type(e).__name__}: {e}",
            "base_url": service_base(kind),
            "degraded": True,
            "local_ready": False,
            "model_installed": False,
            "download_required": True,
            "size_mb": 0,
            "quality_gate": "",
            "gate_note": "",
            "runtime_venv": "",
            "runtime_installer": "",
        }


def all_snapshots() -> Dict[str, Any]:
    """音频 / 视频两个服务的汇总快照。"""
    return {kind: snapshot(kind) for kind in _CONNECTORS}
