"""能力网关：逐 adapter 解析 profile，云侧再分派 provider。

依据 capability.json v1.1（granularity=per_adapter）与架构 §7.2（逐 adapter 分档）。
本文件只做「选择与装配」，不含任何业务逻辑、不发任何网络请求。

v1.2 变更（ADR-0002 回归线性）：
- 删除 resolve_by_node / iter_node_types / node_id / graph_id（画布产物）。
- resolve(adapter, machine, manual_override, provider) 回归 1.0 口径：
  本地优先，未过检测转 cloud，云无 Key 由调度器 preflight 引导去配置。
"""
from dataclasses import dataclass
from typing import Dict, Optional
import json, os

_CAP = os.path.join(os.path.dirname(__file__), "contracts", "capability.json")


@dataclass
class MachineProfile:
    gpu: str = ""            # "nvidia" / ""（无 N 卡）
    vram_gb: float = 0.0
    model_files_ok: bool = False
    ffmpeg_ok: bool = False
    ollama_ok: bool = False
    rvc_ok: bool = False
    net_ok: bool = False

    def local_ok(self, adapter: str) -> bool:
        if self.gpu.lower() != "nvidia" or self.vram_gb < 8:
            return False
        if not (self.model_files_ok and self.ffmpeg_ok):
            return False
        if adapter == "rewrite" and not self.ollama_ok:
            return False
        if adapter == "tts" and not self.rvc_ok:
            return False
        return True


def load_capability() -> dict:
    with open(_CAP, encoding="utf-8") as f:
        return json.load(f)


def can_cloud(cap: dict, adapter: str) -> bool:
    a = cap["adapters"].get(adapter, {})
    return bool(a.get("cloud"))


def resolve(adapter: str, machine: MachineProfile,
            manual_override: Optional[str] = None,
            provider: Optional[str] = None) -> Dict[str, Optional[str]]:
    """返回 {profile, provider, impl, action}。

    action 取值：run | guide_to_configure | unsupported
    - 本地优先：检测通过即 local，界面零感知。
    - 仅未通过项转 cloud；editor/publisher 无云实现 → 恒 local。
    - 走 cloud 但未配置对应 provider 的 Key → 由 preflight 返回
      blocked_config + guide_to_configure（不报错，见 resolver.preflight）。
    """
    cap = load_capability()

    if adapter not in cap["adapters"]:
        return {"profile": None, "provider": None, "impl": None,
                "action": "unsupported"}

    if manual_override in ("local", "cloud"):
        profile = manual_override
    else:
        profile = "local" if machine.local_ok(adapter) else (
            "cloud" if can_cloud(cap, adapter) else "local"
        )

    if profile == "local":
        return {"profile": "local", "provider": None,
                "impl": f"adapters.local.{adapter}", "action": "run"}

    allowed = cap["adapters"][adapter].get("cloud_providers", [])
    chosen = provider or (allowed[0] if allowed else None)
    if chosen not in cap["providers"]["default"] + cap["providers"]["extensible"]:
        chosen = None
    return {"profile": "cloud", "provider": chosen,
            "impl": f"adapters.cloud.{adapter}", "action": "run"}
