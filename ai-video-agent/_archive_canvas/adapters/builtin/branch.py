"""条件分支节点：按 expr 把输入导向 out_true / out_false。零网络请求。"""
from ..contracts.model import Artifacts, Metadata


def run(ctx: dict) -> Artifacts:
    node_type = ctx.get("adapter", "control.branch")
    expr = (ctx.get("params", {}) or {}).get("expr", "")
    inputs = ctx.get("inputs", {}) or {}
    payload = next(iter(inputs.values()), [{}])
    truthy = bool(expr) and bool(payload)
    return Artifacts(
        job_id=ctx.get("job_id", ""),
        graph_id=ctx.get("graph_id", ""),
        node_id=ctx.get("node_id", ""),
        profile_source="builtin",
        metadata=Metadata(stage=node_type, node_type=node_type),
        outputs={"out_true" if truthy else "out_false": payload[0] if payload else {}},
    )
