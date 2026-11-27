"""离线示例回放节点：从 sample_assets 回填示意产物，零 adapter 调用、零网络、零 Key。

对标春日画布 `春日创作示例.slcanvas` 的「本地示意素材、非模型生成结果」。
"""
from ..contracts.model import Artifacts, Files, Metadata


def run(ctx: dict) -> Artifacts:
    node_type = ctx.get("adapter", "example.replay")
    return Artifacts(
        job_id=ctx.get("job_id", ""),
        graph_id=ctx.get("graph_id", ""),
        node_id=ctx.get("node_id", ""),
        profile_source="example",
        files=Files(
            wav="data/examples/sample_assets/demo.wav",
            mp4="data/examples/sample_assets/demo.mp4",
            srt="data/examples/sample_assets/demo.srt",
            png="data/examples/sample_assets/demo.png",
        ),
        metadata=Metadata(stage=node_type, node_type=node_type,
                          resolution="1080x1920", usage_units=0.0),
    )
