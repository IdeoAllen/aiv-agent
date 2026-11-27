"""抖音链接 / 本地素材输入节点。

一期不解析链接（真实解析属二期 M7），仅把 url 作为声明式输入透传，
产出指向 sample_assets 的示意视频路径。零网络请求。
"""
from ..contracts.model import Artifacts, Files, Metadata, Error


def run(ctx: dict) -> Artifacts:
    params = ctx.get("params", {}) or {}
    node_type = ctx.get("adapter", "input.douyin")
    return Artifacts(
        job_id=ctx.get("job_id", ""),
        graph_id=ctx.get("graph_id", ""),
        node_id=ctx.get("node_id", ""),
        profile_source="builtin",
        files=Files(mp4=params.get("url", "") or "data/examples/sample_assets/demo.mp4"),
        metadata=Metadata(stage=node_type, node_type=node_type),
    )
