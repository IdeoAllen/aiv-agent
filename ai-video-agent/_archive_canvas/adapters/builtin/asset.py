"""静态素材 / 提示词 / 剧本 / 分镜 / 注释 / 编组节点。

统一 run(ctx) -> Artifacts，零网络、零模型。产出即节点声明的本地素材路径，
并带 disclaimer「本地示意素材、非模型生成结果」。
"""
from ..contracts.model import Artifacts, Files, Metadata, Error


def run(ctx: dict) -> Artifacts:
    params = ctx.get("params", {}) or {}
    node_type = ctx.get("adapter", "")
    path = params.get("path", "")
    body = params.get("body", params.get("template", ""))

    art = Artifacts(
        job_id=ctx.get("job_id", ""),
        graph_id=ctx.get("graph_id", ""),
        node_id=ctx.get("node_id", ""),
        profile_source="builtin",
        metadata=Metadata(stage=node_type, node_type=node_type,
                          created_at=ctx.get("ts", "")),
    )
    # 按 node_type 把素材放进对应 files 字段（仅示意，不读文件）
    if node_type in ("asset.audio",):
        art.files.wav = path
    elif node_type in ("asset.video",):
        art.files.mp4 = path
    elif node_type in ("asset.image", "ref.image"):
        art.files.png = path
    else:
        # 文本类：正文塞进 metadata 约定的 srt 占位（示意）
        art.files.srt = body
    return art
