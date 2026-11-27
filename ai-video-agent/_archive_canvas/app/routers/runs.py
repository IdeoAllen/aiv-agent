"""运行 / 重试 / 取消 / 进度查询 / 示例运行。

运行在后台线程执行（单 worker），通过 EventBus 广播 ProgressEvent 给 WS。
"""
from __future__ import annotations

import json
import threading
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import db
from ..services import dag
from ..services.events import bus, make_emitter
from ..services.scheduler import Scheduler
from ..services.example_runner import build_example_scheduler

router = APIRouter(prefix="/api/runs", tags=["runs"])

# 单 worker：保证「不并发 GPU 任务」，即使多请求也串行
_worker_lock = threading.Lock()
_running_jobs: Dict[str, str] = {}       # job_id -> state


class RunIn(BaseModel):
    graph_id: str
    mode: str = "full"                    # full | example
    step_ms: Optional[int] = None


class RetryIn(BaseModel):
    node_id: str


def _conn():
    return db.init()


@router.post("")
def start_run(body: RunIn):
    conn = _conn()
    row = conn.execute("SELECT is_example FROM graphs WHERE id=?",
                       (body.graph_id,)).fetchone()
    if not row:
        raise HTTPException(404, "graph not found")
    mode = body.mode
    if mode == "example" or (mode == "full" and row["is_example"]):
        mode = "example"

    emit = make_emitter()

    def _work():
        with _worker_lock:
            c = _conn()
            try:
                if mode == "example":
                    s = build_example_scheduler(c, emit=emit,
                                                step_ms=body.step_ms or 0)
                else:
                    s = Scheduler(c, emit=emit, step_ms=body.step_ms or 0)
                job_id = s.run(body.graph_id, mode=mode)
                _running_jobs[job_id] = "done"
            except dag.GraphValidationError as e:
                emit({"type": "GraphError", "issues": e.issues,
                      "graph_id": body.graph_id})
            except Exception as e:
                emit({"type": "RunError", "message": str(e),
                      "graph_id": body.graph_id})

    # 先做一次同步校验，尽早把 400 返回给前端
    try:
        g = json.loads(conn.execute(
            "SELECT canvas_json FROM graphs WHERE id=?", (body.graph_id,)).fetchone()["canvas_json"])
        issues = dag.validate(g)
    except dag.GraphValidationError as e:
        raise HTTPException(400, detail=e.issues)
    t = threading.Thread(target=_work, daemon=True)
    t.start()
    return {"ok": True, "mode": mode, "graph_id": body.graph_id,
            "issues": issues, "message": "运行已在后台启动，进度经 /ws/progress 推送"}


@router.post("/{job_id}/retry")
def retry_node(job_id: str, body: RetryIn):
    conn = _conn()
    row = conn.execute("SELECT graph_id FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "job not found")
    emit = make_emitter()

    def _work():
        with _worker_lock:
            s = Scheduler(_conn(), emit=emit)
            s.retry(job_id, body.node_id)

    threading.Thread(target=_work, daemon=True).start()
    return {"ok": True, "job_id": job_id, "node_id": body.node_id,
            "message": "已标脏该节点及下游并重跑"}


@router.post("/{job_id}/cancel")
def cancel(job_id: str):
    conn = _conn()
    conn.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job_id,))
    conn.commit()
    return {"ok": True, "job_id": job_id, "message": "取消请求已登记，节点边界生效"}


@router.get("/jobs")
def list_jobs():
    conn = _conn()
    rows = conn.execute(
        """SELECT id, graph_id, trigger_mode, aggregate_state, state,
                  created_at, finished_at FROM jobs ORDER BY created_at DESC LIMIT 50"""
    ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/{job_id}")
def job_status(job_id: str):
    conn = _conn()
    job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        raise HTTPException(404, "job not found")
    runs = conn.execute(
        """SELECT node_id, state, attempt, profile_source, provider, impl,
                  cache_hit, error_code, error_message, percent, elapsed_ms,
                  started_at, finished_at
           FROM node_runs WHERE job_id=? ORDER BY started_at""", (job_id,)).fetchall()
    return {"job": dict(job), "node_runs": [dict(r) for r in runs],
            "events": bus.history(job_id)}


@router.get("/events/history")
def events_history(job_id: Optional[str] = None):
    return {"items": bus.history(job_id)}
