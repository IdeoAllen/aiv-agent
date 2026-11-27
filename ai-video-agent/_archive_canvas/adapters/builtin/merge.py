"""汇聚节点：合并多路输入。零网络请求。"""
from ..contracts.model import Artifacts, Metadata


def run(ctx: dict) -> Artifacts:
    node_type = ctx.get("adapter", "control.merge")
    strategy = (ctx.get("params", {}) or {}).get("strategy", "concat")
    merged = []
    for items in (ctx.get("inputs", {}) or {}).values():
        merged.extend(items)
    return Artifacts(
        job_id=ctx.get("job_id", ""),
        graph_id=ctx.get("graph_id", ""),
        node_id=ctx.get("node_id", ""),
        profile_source="builtin",
        metadata=Metadata(stage=node_type, node_type=node_type),
        outputs={"out": {"strategy": strategy, "items": merged}},
    )
