"""双闭环 P1 · 爆款拆解落库（ADR-0030）。

纯标准库 + 传入的 sqlite3 连接：不起 FastAPI、不跑推理、零网络，可离线单独验证。
对应 0006_closed_loop.sql 已建好的 inspirations 表；P0 时该表「已建未写入」，P1 启用写入。

红线：不改写 jobs / stage_metrics 写入逻辑，不动 config.STAGES，不改 8 环节链。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_JSON_COLS = ("structure_json", "pacing_json", "keywords_json", "highlight_json")
_INSERT_COLS = (
    "id", "project_id", "source_platform", "source_url", "input_kind",
    "raw_excerpt", "hook_type", "hook_text", "structure_json", "pacing_json",
    "emotion", "keywords_json", "duration_sec", "highlight_json",
    "reusable_template", "engine", "created_at",
)
# PATCH 白名单：只许人工修订结构化字段，禁止任意列注入
_PATCHABLE = frozenset((
    "raw_excerpt", "hook_type", "hook_text", "structure_json", "pacing_json",
    "emotion", "keywords_json", "duration_sec", "highlight_json",
    "reusable_template",
))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    """安全序列化：不可序列化对象降级为字符串，绝不向外抛异常。"""
    try:
        return json.dumps(value if value is not None else {},
                          ensure_ascii=False, default=str)
    except Exception:
        return "{}"


def _to_dict(row) -> Dict[str, Any]:
    d = dict(row)
    for col in _JSON_COLS:
        try:
            d[col] = json.loads(d.get(col) or "{}")
        except Exception:
            d[col] = {}
    return d


def create(conn, *, analyzed: Dict[str, Any], project_id: str = "") -> Dict[str, Any]:
    """写一行 inspirations，并把 inspiration_id 回连到 projects。

    project_id 不存在时仍可入库（inspirations.project_id 可空：仅入库未生产）。
    回连只 UPDATE 两列，不覆盖项目其它字段。
    """
    iid = uuid.uuid4().hex
    a = analyzed
    values = (
        iid, project_id or None,
        a.get("source_platform"), a.get("source_url"),
        a.get("input_kind"), a.get("raw_excerpt"),
        a.get("hook_type"), a.get("hook_text"),
        _json(a.get("structure_json")), _json(a.get("pacing_json")),
        a.get("emotion"), _json(a.get("keywords_json")),
        a.get("duration_sec"), _json(a.get("highlight_json")),
        a.get("reusable_template"), a.get("engine"), _now(),
    )
    conn.execute(
        "INSERT INTO inspirations({}) VALUES ({})".format(
            ", ".join(_INSERT_COLS), ", ".join("?" for _ in _INSERT_COLS)),
        values)
    if project_id:
        conn.execute(
            "UPDATE projects SET inspiration_id=?, updated_at=? WHERE id=?",
            (iid, _now(), project_id))
    conn.commit()
    return get(conn, iid)  # type: ignore[return-value]


def get(conn, insp_id: str) -> Optional[Dict[str, Any]]:
    r = conn.execute("SELECT * FROM inspirations WHERE id=?", (insp_id,)).fetchone()
    return _to_dict(r) if r else None


def list_for_project(conn, project_id: str = "", limit: int = 50) -> List[Dict[str, Any]]:
    lim = max(1, min(int(limit), 500))
    if project_id:
        rows = conn.execute(
            """SELECT * FROM inspirations WHERE project_id=?
               ORDER BY created_at DESC LIMIT ?""", (project_id, lim)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM inspirations ORDER BY created_at DESC LIMIT ?",
            (lim,)).fetchall()
    return [_to_dict(r) for r in rows]


def patch(conn, insp_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """人工修订结构化字段；只更新白名单内、实际提交的字段。"""
    safe = {k: (_json(v) if k in _JSON_COLS else v)
            for k, v in fields.items() if k in _PATCHABLE and v is not None}
    if not safe:
        return get(conn, insp_id)
    sql = ", ".join(f"{k}=?" for k in safe)
    conn.execute(f"UPDATE inspirations SET {sql} WHERE id=?",
                 (*safe.values(), insp_id))
    conn.commit()
    return get(conn, insp_id)


def health(conn) -> Dict[str, Any]:
    """表 / 列 / 视图就绪状态与落库量，供只读 API 与离线断言核对。"""
    has = bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='inspirations'").fetchone())
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(inspirations)")} if has else set()
    linked = (conn.execute(
        "SELECT COUNT(*) FROM projects WHERE inspiration_id IS NOT NULL AND inspiration_id<>''"
    ).fetchone()[0] if has else 0)
    count = conn.execute("SELECT COUNT(*) FROM inspirations").fetchone()[0] if has else 0
    return {
        "ok": has and bool(cols),
        "table": has,
        "columns_ok": _INSERT_COLS == tuple(c for c in _INSERT_COLS if c in cols),
        "rows": count,
        "projects_linked": linked,
        "engine": "local_llm",
        "network": "none",
    }
