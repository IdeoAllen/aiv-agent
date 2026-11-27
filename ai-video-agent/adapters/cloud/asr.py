"""云 ASR · cloud 三方 API（BYOK 直连） 实现（骨架占位，一期不实现）。

路径：volcengine 录音识别极速版 / dashscope Paraformer + 标点恢复
统一签名：run(ctx) -> Artifacts，见 contracts/model.py
仅当设备检测未通过才被选中；provider 由 registry.resolve 分派。
Key 由调用方从本机加密存储注入 ctx['credentials']，本文件不读环境变量、不发请求。
BYOK 直连：usage_units 恒为 0（不扣平台额度）。
"""
from ..contracts.model import Artifacts, Files, Metadata, Error


def run(ctx: dict) -> Artifacts:
    """ctx: {job_id, adapter, provider, inputs, on_progress, cancel_requested}

    TODO(一期之后)：实现真实调用，产出必须满足 contracts/artifacts.schema.json。
    当前为占位：返回结构化结果，明确标注未实现，绝不发网络请求。
    """
    return Artifacts(
        job_id=ctx.get("job_id", ""),
        profile_source="cloud",
        provider=ctx.get("provider") if "cloud" == "cloud" else None,
        metadata=Metadata(stage=ctx.get("adapter", "")),
        error=Error(code="NOT_IMPLEMENTED", retryable=False,
                    message="骨架占位，一期未实现"),
    )
