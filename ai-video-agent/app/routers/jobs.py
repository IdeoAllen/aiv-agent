"""任务运行：stage 入队 / 重试 / 取消 / 进度查询（线性流水线口径）。

运行在后台线程执行（全局单 worker），经 EventBus 广播 ProgressEvent 给 WS。
"""
from __future__ import annotations

import threading
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import config, db
from ..services.events import bus, make_emitter
from ..services.scheduler import Scheduler

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

# 单 worker：保证「不并发 GPU 任务」，即使多请求也串行
_worker_lock = threading.Lock()


def _conn():
    return db.init()


def _make_scheduler(conn, step_ms: Optional[int] = None) -> Scheduler:
    emit = make_emitter()
    # 云 Key 是否已配置：任一默认 provider 配好即认为可走云
    from license import keyring
    key_ok = any(keyring.has_secret(keyring.key_name(p))
                 for p in ("volcengine", "dashscope"))
    return Scheduler(conn, emit=emit, key_configured=key_ok, step_ms=step_ms)


class RunIn(BaseModel):
    project_id: str
    mode: str = "normal"                  # normal | example
    from_stage: Optional[str] = None
    step_ms: Optional[int] = None


@router.post("")
def start_run(body: RunIn):
    conn = _conn()
    proj = conn.execute("SELECT id FROM projects WHERE id=?",
                        (body.project_id,)).fetchone()
    if not proj:
        raise HTTPException(404, "project not found")
    if body.from_stage and body.from_stage not in config.STAGES:
        raise HTTPException(400, f"unknown stage: {body.from_stage}")

    def _work():
        with _worker_lock:
            c = _conn()
            try:
                s = _make_scheduler(c, step_ms=body.step_ms)
                s.run_project(body.project_id, mode=body.mode,
                              from_stage=body.from_stage)
            except Exception as e:
                make_emitter()({"type": "RunError", "message": str(e),
                                "project_id": body.project_id})

    threading.Thread(target=_work, daemon=True).start()
    return {"ok": True, "mode": body.mode, "project_id": body.project_id,
            "message": "流水线已在后台启动，进度经 /ws/progress 推送"}


@router.post("/{job_id}/retry")
def retry_stage(job_id: str):
    conn = _conn()
    row = conn.execute("SELECT id FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "job not found")

    def _work():
        with _worker_lock:
            s = _make_scheduler(_conn())
            s.retry_stage(job_id)

    threading.Thread(target=_work, daemon=True).start()
    return {"ok": True, "job_id": job_id, "message": "已从该 stage 重跑（上游命中缓存零开销）"}


@router.post("/{job_id}/cancel")
def cancel(job_id: str):
    conn = _conn()
    if not conn.execute("SELECT id FROM jobs WHERE id=?", (job_id,)).fetchone():
        raise HTTPException(404, "job not found")
    conn.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job_id,))
    conn.commit()
    return {"ok": True, "job_id": job_id, "message": "取消请求已登记，stage 边界生效"}


@router.get("")
def list_jobs(project_id: Optional[str] = None, limit: int = 50):
    conn = _conn()
    if project_id:
        rows = conn.execute(
            """SELECT * FROM jobs WHERE project_id=? ORDER BY created_at DESC LIMIT ?""",
            (project_id, limit)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
            (limit,)).fetchall()
    return {"items": [dict(r) for r in rows],
            "stages": list(config.STAGES)}


@router.get("/{job_id}")
def job_status(job_id: str):
    conn = _conn()
    job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        raise HTTPException(404, "job not found")
    siblings = conn.execute(
        """SELECT id, stage, state, percent, elapsed_ms, profile_source, provider,
                  cache_hit, error_code, error_message, attempt, upstream_dirty
           FROM jobs WHERE project_id=? AND mode=?
           ORDER BY created_at""",
        (job["project_id"], job["mode"] or "normal")).fetchall()
    return {"job": dict(job), "stages": [dict(r) for r in siblings],
            "events": bus.history(job_id)}


@router.get("/events/history")
def events_history(job_id: Optional[str] = None):
    return {"items": bus.history(job_id)}
