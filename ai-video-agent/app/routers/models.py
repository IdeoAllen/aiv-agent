"""模型管理：平台/接口配置 / 模型列表 / 测试连接 / 本机模型探测。

对齐 capability.json v2.0 的「切换平台不发请求」口径：
- 保存 Key 只写本机加密存储；
- 「测试连接」一期为**声明式**（校验 Key 是否已配置 + 返回拟访问端点），
  不真的发网络请求（真实探测属二期 M7）。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from .. import config
from adapters.contracts.model import STAGES, STAGE_ADAPTER
from adapters.registry import load_capability
from license import keyring

router = APIRouter(prefix="/api/models", tags=["models"])


class ProviderConfigIn(BaseModel):
    provider: str
    api_key: str = ""          # 留空 = 保留已保存凭证
    endpoint: str = ""


class TestConnIn(BaseModel):
    provider: str


@router.get("/providers")
def providers():
    cap = load_capability()
    out = []
    for p in cap["providers"]["default"] + cap["providers"]["extensible"]:
        info = cap["providers"].get(p, {})
        out.append({
            "id": p,
            "name": info.get("name", p),
            "base": info.get("base", ""),
            "capabilities": info.get("capabilities", {}),
            "key_configured": keyring.has_secret(keyring.key_name(p)),
        })
    return {"default": cap["providers"]["default"],
            "extensible": cap["providers"]["extensible"],
            "items": out,
            "key_storage": cap["providers"]["key_storage"],
            "check_policy": cap["providers"]["check_policy"]}


@router.post("/config")
def save_config(body: ProviderConfigIn):
    if body.api_key:
        keyring.save_api_key(body.provider, body.api_key)
    return {"ok": True, "provider": body.provider,
            "key_configured": keyring.has_secret(keyring.key_name(body.provider)),
            "message": "已保存到本机加密存储（留空则保留原凭证）"}


@router.post("/test-connection")
def test_connection(body: TestConnIn):
    """声明式测试：不发网络请求，只回报配置状态与拟访问端点。"""
    cap = load_capability()
    info = cap["providers"].get(body.provider, {})
    configured = keyring.has_secret(keyring.key_name(body.provider))
    return {
        "ok": configured,
        "provider": body.provider,
        "endpoint": info.get("base", ""),
        "sent_request": False,
        "message": ("已配置 Key；切换/测试平台不会发送请求" if configured
                    else "尚未配置该服务商的 API Key，去配置"),
        "action": None if configured else "guide_to_configure",
    }


@router.get("/list")
def model_list():
    """逐 stage 给出实现映射（本地 / 云 API 两套）。"""
    cap = load_capability()
    items = []
    for stage in STAGES:
        adapter = STAGE_ADAPTER[stage]
        a = cap["adapters"].get(adapter, {})
        items.append({
            "stage": stage,
            "adapter": adapter,
            "mode": "title" if stage == "title" else
                    ("cover" if stage == "cover" else ""),
            "local": bool(a.get("local")),
            "cloud": bool(a.get("cloud")),
            "providers": a.get("cloud_providers", []),
        })
    return {"items": items}


@router.get("/local-probe")
def local_probe():
    """本机模型/硬件探测（一期声明式，二期 M6 接独立检测工具）。"""
    cap = load_capability()
    return {
        "declared": True,
        "requirements": cap["detect"]["requirements"],
        "recommended_tier": cap["detect"]["recommended_tier"],
        "minimum_tier": cap["detect"]["minimum_tier"],
        "message": "一期为声明式检测；真实 GPU/显存/模型目录探测在二期 Electron 壳接入",
    }


@router.get("/capability")
def capability():
    return load_capability()


@router.get("/local-models")
def local_models_status():
    """ADR-0138：本地模型 / 独立运行时清单 + 本机就位状态（只读，不触发下载）。

    聚合 ``local_models`` 清单元数据与 ``discovery`` 快照的本地引擎就位判定；
    下载执行（独立安装器 / 权重拉取 / 进度 / 校验 / 续传）属后续接入，本端点不下载。
    """
    from adapters.local import local_models
    from adapters.local.services import discovery

    # 模型清单 key → 服务 kind（audio=tts，video=lipsync）
    _KIND = {"tts": "audio", "lipsync": "video"}
    items: Dict[str, Any] = {}
    for mk, summ in local_models.LIST.items():
        snap = discovery.snapshot(_KIND[mk])
        items[mk] = {
            **local_models.summary(mk),
            "local_ready": snap["local_ready"],
            "model_installed": snap["model_installed"],
            "download_required": snap["download_required"],
            "enabled": snap["enabled"],
            "provider": snap["provider"],
        }
    return {"items": items}


@router.post("/download/{kind}")
def start_model_download(kind: str):
    """启动本地权重后台下载（断点续传 / 渠道兜底）；已在跑不重复。"""
    from adapters.local import model_downloader
    try:
        return model_downloader.start(kind)
    except ValueError as e:
        return {"error": str(e), "status": "error"}


@router.get("/download/{kind}/status")
def model_download_status(kind: str):
    """查询本地权重下载进度（不触发下载）。"""
    from adapters.local import model_downloader
    try:
        return model_downloader.status(kind)
    except ValueError as e:
        return {"error": str(e), "status": "error"}


@router.get("/llm-status")
def llm_status():
    """ADR-0063: which Doubao entry point is active, and which ones are unusable.

    Read-only: only inspects key shape + configured base, never sends a request.
    """
    from adapters.local import engines as eng
    cap = load_capability()
    items = []
    for pid in cap["providers"]["default"] + cap["providers"]["extensible"]:
        info = cap["providers"].get(pid, {})
        try:
            key = keyring.get_api_key(pid) or ""
        except Exception:
            key = ""
        cls = eng.classify_llm_key(key, info.get("base", ""))
        items.append({"id": pid, "name": info.get("name", pid),
                      "base": info.get("base", ""),
                      "key_configured": bool(key),
                      "key_kind": cls.get("kind"), "key_label": cls.get("label"),
                      "usable": bool(cls.get("usable")),
                      "compat": cls.get("compat"),
                      "reason": cls.get("reason"),
                      "account_note": cls.get("account_note")})
    act = eng.llm_byok() or {}
    return {"active": ({k: act.get(k) for k in
                        ("provider", "base_url", "model", "key_kind", "key_label")}
                       if act else None),
            "edition": eng.model_edition() or "default",
            "editions": cap.get("editions") or {},
            "items": items,
            "note": "豆包个人版与企业版共用同一套方舟 Key，差别在模型/接入点是否开通；"
                    "飞书接入需 tenant_access_token，本版本不支持；豆包网页版无公开 API。"}
