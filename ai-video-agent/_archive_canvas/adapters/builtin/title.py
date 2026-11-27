"""标题话题节点（mode=title）。

一期走 prompts/title.md 模板做占位，不调用模型；二期由 cloud.rewrite / local.rewrite
以 mode=title 真实生成。零网络请求。
"""
from ..contracts.model import Artifacts, Metadata, Error


def run(ctx: dict) -> Artifacts:
    node_type = ctx.get("adapter", "process.title")
    params = ctx.get("params", {}) or {}
    script = ""
    for items in (ctx.get("inputs", {}) or {}).values():
        for it in items:
            script += str(it.get("files", {}).get("srt", "") or "")
    titles = {
        "prompt": params.get("prompt", "prompts/title.md"),
        "count": params.get("count", 5),
        "topics": params.get("topics", 8),
        "source_len": len(script),
        "placeholder": True,
    }
    art = Artifacts(
        job_id=ctx.get("job_id", ""),
        graph_id=ctx.get("graph_id", ""),
        node_id=ctx.get("node_id", ""),
        profile_source="builtin",
        metadata=Metadata(stage=node_type, node_type=node_type),
    )
    art.outputs = {"titles": titles}
    return art
