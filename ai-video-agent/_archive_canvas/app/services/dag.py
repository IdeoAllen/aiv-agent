"""DAG 图算法 · 纯标准库（不依赖 FastAPI / pydantic，可直接单测）。

职责：
- load_node_defs：读取 node_ports.schema.json 的 nodeDefs（前后端单一数据源）
- validate：端口类型匹配 / 环检测 / 必填输入 / 孤立节点 / 汇聚合法性
- topo_sort：Kahn 拓扑排序（带稳定序）
- dirty_downstream：沿边向下游 BFS 标脏
- input_hash：节点输入指纹（不含 Key 明文）
- build_ctx_inputs：按边取上游节点输出，组装下游 ctx['inputs']

设计要点：一条 edge 传 outputs[source_port]；下游按 target_port 聚合为列表。
"""
from __future__ import annotations

import hashlib
import heapq
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .. import config

# ---------- 节点定义表 ----------

def load_node_defs(path: Optional[Path] = None) -> Dict[str, dict]:
    p = Path(path) if path else config.NODE_PORTS_PATH
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    return {d["type"]: d for d in raw.get("nodeDefs", [])}


def port_def(defs: Dict[str, dict], node_type: str,
             direction: str, port_id: str) -> Optional[dict]:
    """direction: 'inputs' | 'outputs'"""
    d = defs.get(node_type)
    if not d:
        return None
    for p in d["ports"].get(direction, []):
        if p["id"] == port_id:
            return p
    return None


def port_type_compatible(src: str, dst: str) -> bool:
    return src == dst or src == "any" or dst == "any"


# ---------- 校验 ----------

class GraphValidationError(Exception):
    """校验不通过（error 级），带结构化 issues 供 API 返回。"""
    def __init__(self, issues: List[dict]):
        self.issues = issues
        super().__init__("; ".join(i["message"] for i in issues))


def validate(graph: dict, defs: Optional[Dict[str, dict]] = None) -> List[dict]:
    """返回 issues 列表：[{level, code, node_ids, message}]。

    level=error 时抛 GraphValidationError（调用方捕获转 400）；
    level=warn 仅返回（孤立节点告警，不阻断）。
    """
    defs = defs or load_node_defs()
    nodes = {n["id"]: n for n in graph.get("nodes", [])}
    edges = graph.get("edges", [])
    issues: List[dict] = []

    def add(level, code, message, node_ids=None):
        issues.append({"level": level, "code": code,
                       "message": message, "node_ids": node_ids or []})

    # 1) 节点类型合法
    for nid, n in nodes.items():
        if n.get("node_type") not in defs:
            add("error", "UNKNOWN_NODE_TYPE",
                f"节点 {nid} 的类型 {n.get('node_type')} 未登记", [nid])

    # 2) 边端点 / 端口 / 类型匹配 / 汇聚合法性
    indeg_target_port: Dict[Tuple[str, str], int] = {}
    connected_targets: set = set()
    connected_sources: set = set()
    for e in edges:
        s, t = e.get("source"), e.get("target")
        sh = e.get("sourceHandle") or "out"
        th = e.get("targetHandle") or "in"
        if s not in nodes or t not in nodes:
            add("error", "BAD_EDGE", f"连线 {e.get('id')} 指向不存在的节点", [s, t])
            continue
        connected_sources.add(s)
        connected_targets.add(t)
        sdef = port_def(defs, nodes[s]["node_type"], "outputs", sh)
        tdef = port_def(defs, nodes[t]["node_type"], "inputs", th)
        if sdef is None:
            add("error", "BAD_SOURCE_PORT",
                f"节点 {s} 无输出端口 {sh}", [s])
        if tdef is None:
            add("error", "BAD_TARGET_PORT",
                f"节点 {t} 无输入端口 {th}", [t])
        if sdef and tdef and not port_type_compatible(sdef["type"], tdef["type"]):
            add("error", "PORT_TYPE_MISMATCH",
                f"端口类型不匹配：{s}.{sh}({sdef['type']}) → {t}.{th}({tdef['type']})",
                [s, t])
        # 汇聚：非 multiple 的输入端口只允许一条入边
        key = (t, th)
        indeg_target_port[key] = indeg_target_port.get(key, 0) + 1
        if tdef and not tdef.get("multiple") and indeg_target_port[key] > 1:
            add("error", "PORT_NOT_MULTIPLE",
                f"节点 {t} 的输入端口 {th} 不允许汇聚（多条入边）", [t])

    # 3) 必填输入
    for nid, n in nodes.items():
        d = defs.get(n.get("node_type"))
        if not d:
            continue
        for p in d["ports"]["inputs"]:
            if p.get("required"):
                linked = any(e.get("target") == nid
                             and (e.get("targetHandle") or "in") == p["id"]
                             for e in edges)
                if not linked:
                    add("error", "MISSING_REQUIRED_INPUT",
                        f"节点 {nid}({n['node_type']}) 的必填输入 {p['id']}({p['display']}) 未连接",
                        [nid])

    # 4) 环检测（topo 内部做，此处只收集成环节点）
    try:
        topo_sort(nodes, edges)
    except CycleError as ce:
        add("error", "CYCLE", "图中存在环，无法执行", list(ce.node_ids))

    # 5) 孤立节点告警（既无入边也无出边，且非 group/annotation）
    for nid, n in nodes.items():
        if nid not in connected_sources and nid not in connected_targets:
            cat = defs.get(n.get("node_type"), {}).get("category")
            if cat not in ("group", "asset", "input"):
                add("warn", "ISOLATED_NODE", f"节点 {nid} 未连接任何连线", [nid])

    errors = [i for i in issues if i["level"] == "error"]
    if errors:
        raise GraphValidationError(errors)
    return issues


# ---------- 拓扑排序 ----------

class CycleError(Exception):
    def __init__(self, node_ids: List[str]):
        self.node_ids = node_ids
        super().__init__("cycle detected")


def topo_sort(nodes: Dict[str, dict], edges: List[dict]) -> List[str]:
    """Kahn 拓扑排序。用 graph 中 nodes 的原始顺序作为稳定 tie-break。"""
    ids = list(nodes.keys())
    order_idx = {nid: i for i, nid in enumerate(ids)}
    succ: Dict[str, List[str]] = {nid: [] for nid in ids}
    indeg: Dict[str, int] = {nid: 0 for nid in ids}
    for e in edges:
        s, t = e.get("source"), e.get("target")
        if s in succ and t in indeg:
            succ[s].append(t)
            indeg[t] += 1
    heap = [(order_idx[n], n) for n in ids if indeg[n] == 0]
    heapq.heapify(heap)
    out: List[str] = []
    while heap:
        _, n = heapq.heappop(heap)
        out.append(n)
        for m in succ[n]:
            indeg[m] -= 1
            if indeg[m] == 0:
                heapq.heappush(heap, (order_idx[m], m))
    if len(out) != len(ids):
        raise CycleError([n for n in ids if indeg[n] > 0])
    return out


def successors(nodes: Dict[str, dict], edges: List[dict]) -> Dict[str, List[str]]:
    succ: Dict[str, List[str]] = {nid: [] for nid in nodes}
    for e in edges:
        s, t = e.get("source"), e.get("target")
        if s in succ and t in nodes:
            succ[s].append(t)
    return succ


def dirty_downstream(start: str, succ: Dict[str, List[str]]) -> List[str]:
    """沿边向下游 BFS，返回含 start 的待重跑子图（稳定序）。"""
    seen = {start}
    queue = [start]
    out: List[str] = []
    while queue:
        n = queue.pop(0)
        out.append(n)
        for m in succ.get(n, []):
            if m not in seen:
                seen.add(m)
                queue.append(m)
    return out


# ---------- 指纹与按边取输入 ----------

def input_hash(node: dict, upstream_hashes: List[str],
               impl: str, profile: str, provider: Optional[str],
               impl_version: str = "1") -> str:
    """节点输入指纹。不含 Key 明文（只含 provider 名），保证缓存判定稳定。"""
    payload = {
        "params": node.get("params", {}),
        "impl": impl, "impl_version": impl_version,
        "profile": profile, "provider": provider,
        "upstream": sorted(upstream_hashes),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_ctx_inputs(node_id: str, edges: List[dict],
                     outputs_by_node: Dict[str, Dict[str, Any]]) -> Dict[str, List[Any]]:
    """下游 ctx['inputs'] = {target_port: [上游 outputs[source_port], ...]}"""
    result: Dict[str, List[Any]] = {}
    for e in edges:
        if e.get("target") != node_id:
            continue
        th = e.get("targetHandle") or "in"
        sh = e.get("sourceHandle") or "out"
        upstream = outputs_by_node.get(e.get("source"), {})
        if sh in upstream:
            result.setdefault(th, []).append(upstream[sh])
    return result
