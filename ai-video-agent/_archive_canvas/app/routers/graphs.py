"""图 CRUD / 导入导出 / 预设 / 示例 / 节点定义表。"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException
from pydantic import ValidationError

from .. import config, db
from ..schemas.graph import GraphCreate, GraphUpdate, GraphOut, GraphListOut, ImportOut
from ..schemas.ports import NodeDefsOut, NodeDefOut, Port, PortType
from ..services import dag

router = APIRouter(prefix="/api/graphs", tags=["graphs"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _preset_key(filename: str) -> str:
    """default_pipeline.aivcanvas.json -> default_pipeline"""
    return filename[: -len(".aivcanvas.json")] if filename.endswith(".aivcanvas.json") else Path(filename).stem


def _load_preset(preset_key: str) -> Dict[str, Any]:
    # 防目录穿越
    if "/" in preset_key or "\\" in preset_key or ".." in preset_key:
        raise HTTPException(400, "invalid preset_key")
    p = config.PRESETS_DIR / f"{preset_key}.aivcanvas.json"
    if not p.exists():
        raise HTTPException(404, f"preset {preset_key} not found")
    return json.loads(p.read_text(encoding="utf-8"))


def _row_out(row) -> GraphOut:
    g = json.loads(row["canvas_json"])
    return GraphOut(id=row["id"], name=row["name"],
                    schema_version=row["schema_version"],
                    preset_key=row["preset_key"],
                    is_example=bool(row["is_example"]),
                    created_at=row["created_at"], updated_at=row["updated_at"],
                    graph=g)


@router.get("", response_model=GraphListOut)
def list_graphs():
    conn = db.init()
    rows = conn.execute("SELECT * FROM graphs ORDER BY updated_at DESC").fetchall()
    return GraphListOut(items=[_row_out(r) for r in rows])


@router.post("", response_model=GraphOut)
def create_graph(body: GraphCreate):
    conn = db.init()
    g = body.graph or _load_preset(body.preset_key or "default_pipeline")
    gid = "g_" + uuid.uuid4().hex[:12]
    g["graph_id"] = gid
    g["name"] = body.name
    g["schema_version"] = config.SCHEMA_VERSION
    g.setdefault("meta", {})["created_at"] = _now()
    g["meta"]["updated_at"] = _now()
    try:
        dag.validate(g)                       # 保存即校验，错误级拒绝
    except dag.GraphValidationError as e:
        raise HTTPException(400, detail=e.issues)
    conn.execute(
        """INSERT INTO graphs(id,name,schema_version,canvas_json,preset_key,
                              is_example,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (gid, body.name, config.SCHEMA_VERSION,
         json.dumps(g, ensure_ascii=False), body.preset_key,
         1 if body.is_example else 0, _now(), _now()))
    _sync_nodes_edges(conn, gid, g)
    conn.commit()
    return _row_out(conn.execute("SELECT * FROM graphs WHERE id=?", (gid,)).fetchone())


def _sync_nodes_edges(conn, gid: str, g: dict) -> None:
    """把图 JSON 的 nodes/edges 落库（供调度器按 node_id 定位与 dirty 标记）。"""
    conn.execute("DELETE FROM nodes WHERE graph_id = ?", (gid,))
    conn.execute("DELETE FROM edges WHERE graph_id = ?", (gid,))
    for n in g.get("nodes", []):
        conn.execute(
            """INSERT INTO nodes(id,graph_id,node_type,label,impl_key,params_json,
                     profile_override,provider_override,model_key,pos_x,pos_y,
                     group_id,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (n["id"], gid, n["node_type"], n.get("label", ""), n.get("impl_key"),
             json.dumps(n.get("params", {}), ensure_ascii=False),
             n.get("profile_override"), n.get("provider_override"), n.get("model_key"),
             n.get("position", {}).get("x", 0), n.get("position", {}).get("y", 0),
             n.get("group_id"), _now()))
    for e in g.get("edges", []):
        conn.execute(
            """INSERT INTO edges(id,graph_id,source_node_id,source_port,
                     target_node_id,target_port,label,color,created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (e["id"], gid, e["source"], e.get("sourceHandle"),
             e["target"], e.get("targetHandle"), e.get("label", ""),
             e.get("color"), _now()))


@router.get("/node-defs", response_model=NodeDefsOut)
def node_defs():
    raw = json.loads(config.NODE_PORTS_PATH.read_text(encoding="utf-8"))
    items = {}
    for d in raw["nodeDefs"]:
        items[d["type"]] = NodeDefOut(
            type=d["type"], category=d["category"], label=d["label"],
            icon=d.get("icon", ""), color=d.get("color", ""),
            multiInstance=d.get("multiInstance", True),
            defaultProfile=d.get("defaultProfile", "local"),
            defaultProvider=d.get("defaultProvider"),
            defaults=d.get("defaults", {}),
            ports={k: [Port(**p) for p in v]
                   for k, v in d["ports"].items()},
        )
    return NodeDefsOut(items=items,
                       portTypeColors=raw["portTypeColors"],
                       edgePalette=raw["edgePalette"])


@router.get("/presets")
def presets():
    return {"items": [_preset_key(p.name)
                      for p in config.PRESETS_DIR.glob("*.aivcanvas.json")]}


@router.get("/preset/{preset_key}")
def get_preset(preset_key: str):
    return _load_preset(preset_key)


@router.get("/examples")
def examples():
    return {"items": [p.name for p in config.EXAMPLES_DIR.glob("*.aivcanvas.json")]}


@router.get("/example/{name}")
def get_example(name: str):
    p = config.EXAMPLES_DIR / name
    if not p.exists():
        raise HTTPException(404, "example not found")
    return json.loads(p.read_text(encoding="utf-8"))


@router.get("/{graph_id}", response_model=GraphOut)
def get_graph(graph_id: str):
    conn = db.init()
    row = conn.execute("SELECT * FROM graphs WHERE id=?", (graph_id,)).fetchone()
    if not row:
        raise HTTPException(404, "graph not found")
    return _row_out(row)


@router.put("/{graph_id}", response_model=GraphOut)
def update_graph(graph_id: str, body: GraphUpdate):
    conn = db.init()
    row = conn.execute("SELECT * FROM graphs WHERE id=?", (graph_id,)).fetchone()
    if not row:
        raise HTTPException(404, "graph not found")
    g = body.graph or json.loads(row["canvas_json"])
    g["graph_id"] = graph_id
    g["schema_version"] = config.SCHEMA_VERSION
    g.setdefault("meta", {})["updated_at"] = _now()
    try:
        dag.validate(g)
    except dag.GraphValidationError as e:
        raise HTTPException(400, detail=e.issues)
    name = body.name or row["name"]
    g["name"] = name
    conn.execute(
        """UPDATE graphs SET name=?, canvas_json=?, updated_at=? WHERE id=?""",
        (name, json.dumps(g, ensure_ascii=False), _now(), graph_id))
    _sync_nodes_edges(conn, graph_id, g)
    # 参数变更 → 标脏该节点及下游（dirty 传播）
    for nid in body.mark_dirty_nodes:
        conn.execute("UPDATE nodes SET dirty=1 WHERE id=? AND graph_id=?",
                     (nid, graph_id))
    conn.commit()
    return _row_out(conn.execute("SELECT * FROM graphs WHERE id=?", (graph_id,)).fetchone())


@router.delete("/{graph_id}")
def delete_graph(graph_id: str):
    conn = db.init()
    conn.execute("DELETE FROM nodes WHERE graph_id=?", (graph_id,))
    conn.execute("DELETE FROM edges WHERE graph_id=?", (graph_id,))
    conn.execute("DELETE FROM graphs WHERE id=?", (graph_id,))
    conn.commit()
    return {"ok": True}


@router.get("/{graph_id}/export")
def export_graph(graph_id: str):
    conn = db.init()
    row = conn.execute("SELECT canvas_json FROM graphs WHERE id=?", (graph_id,)).fetchone()
    if not row:
        raise HTTPException(404, "graph not found")
    return json.loads(row["canvas_json"])


@router.post("/import", response_model=ImportOut)
def import_graph(payload: Dict[str, Any]):
    """导入 *.aivcanvas.json：版本高于当前拒绝；校验通过才入库。"""
    ver = str(payload.get("schema_version", ""))
    if ver and ver != config.SCHEMA_VERSION:
        return ImportOut(ok=False, message=f"图版本 {ver} 与当前 {config.SCHEMA_VERSION} 不匹配，请升级后再导入")
    try:
        dag.validate(payload)
    except dag.GraphValidationError as e:
        return ImportOut(ok=False, issues=e.issues, message="图校验未通过")
    conn = db.init()
    gid = "g_" + uuid.uuid4().hex[:12]
    payload["graph_id"] = gid
    payload["schema_version"] = config.SCHEMA_VERSION
    conn.execute(
        """INSERT INTO graphs(id,name,schema_version,canvas_json,preset_key,
                              is_example,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (gid, payload.get("name", "导入画布"), config.SCHEMA_VERSION,
         json.dumps(payload, ensure_ascii=False), payload.get("preset_key"),
         1 if payload.get("is_example") else 0, _now(), _now()))
    _sync_nodes_edges(conn, gid, payload)
    conn.commit()
    return ImportOut(ok=True, graph_id=gid, message="导入成功")
