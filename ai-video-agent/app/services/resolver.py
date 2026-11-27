"""adapter 级装配：包一层 registry.resolve，按 stage→adapter 解析。

唯一调用点由 scheduler 使用（1.0 §2.2：每 stage 各调一次）。
MachineProfile 来自本机探测；一期探测为「声明式」，不实际跑 GPU 检测脚本。
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from .. import config
from adapters.contracts.model import STAGE_ADAPTER
from adapters.registry import MachineProfile, resolve

IMPL_VERSION = "1"


def probe_machine() -> MachineProfile:
    """一期声明式探测。

    真实 GPU/显存/模型目录检测属于二期（Electron 壳 + 独立检测工具）。
    一期返回「未知机器」，使 local_ok() 默认 False → 云分支，
    但离线示例与 guide_to_configure 不依赖它。
    """
    return MachineProfile()


def resolve_stage(stage: str, machine: Optional[MachineProfile] = None,
                  manual_override: Optional[str] = None,
                  provider: Optional[str] = None,
                  prefer_real_local: bool = False) -> Dict[str, Any]:
    """对一个 stage 做装配决策。

    返回 {stage, adapter, profile, provider, impl, action, mode, params}
    mode：title 阶段 mode=title；cover 阶段 mode=cover；其余为空。

    prefer_real_local（ADR-0007）：normal 模式开启。本机优先、零调用成本：
    - 已接真实本机推理的 adapter（asr/tts）强制 local，不被声明式空档案判到
      cloud 后因「无 API Key」被 preflight 阻断；
    - 其余「示意占位」环节本来就是本地产物，也统一标 local，避免 UI 误显示
      为云端推理。云端 BYOK 托底仍由 manual_override=cloud 显式开启。
    """
    machine = machine or probe_machine()
    adapter = STAGE_ADAPTER[stage]
    mode = "title" if stage == "title" else ("cover" if stage == "cover" else "")
    if prefer_real_local:
        manual_override = "local"
    r = resolve(adapter, machine, manual_override, provider)
    r.update({"stage": stage, "adapter": adapter, "mode": mode,
              "impl_version": IMPL_VERSION})
    return r


def preflight(stage: str, decision: Dict[str, Any],
              key_configured: bool = True,
              params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, str]]:
    """stage 级预检（复用 capability.json v1.1 的 stage 作用域）。

    返回 None 表示通过；返回 {code, zh, action} 表示需要引导或阻断。
    一期纯 BYOK：quota_sufficient 已 enabled:false，不检查额度。
    """
    with open(config.CAPABILITY_PATH, encoding="utf-8") as f:
        cap = json.load(f)
    params = params or {}
    for chk in cap.get("preflight_checks", []):
        if not chk.get("enabled", True):
            continue
        if stage not in chk.get("stage", []):
            continue
        cid = chk["id"]
        if cid == "key_configured" and decision.get("profile") == "cloud" and not key_configured:
            return {"code": cid, "zh": chk["zh"],
                    "action": chk.get("action", "guide_to_configure")}
        if cid == "reference_required" and not params.get("avatar_id"):
            return {"code": cid, "zh": chk["zh"], "action": "guide_to_configure"}
        if cid == "ratio_supported":
            ratio = params.get("resolution", "1080x1920")
            if ratio != "1080x1920":
                return {"code": cid, "zh": chk["zh"], "action": "guide_to_configure"}
    return None
