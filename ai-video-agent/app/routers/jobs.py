"""任务运行：stage 入队 / 重试 / 取消 / 进度查询（线性流水线口径）。

运行在后台线程执行（全局单 worker），经 EventBus 广播 ProgressEvent 给 WS。
"""
from __future__ import annotations

import threading
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import config, db, identity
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
    single: bool = False                  # ADR-0056：单步只跑该环节（4.0 每步可返回调整）
    # ADR-0128：4.0 口播参数契约覆盖（任意组合参数一次调用贯通 8 stage）。
    # 字段/枚举/默认值逐字对齐 4.0，见 adapters/contracts/koubo_params_4_0.json。
    # 不传 = 完全回落项目 meta，历史行为逐字不变；界面零改。
    params: Optional[dict] = None


@router.post("")
def start_run(body: RunIn):
    conn = _conn()
    identity.assert_project(conn, body.project_id)
    proj = conn.execute("SELECT id FROM projects WHERE id=?",
                        (body.project_id,)).fetchone()
    if not proj:
        raise HTTPException(404, "project not found")
    if body.from_stage and body.from_stage not in config.STAGES:
        raise HTTPException(400, f"unknown stage: {body.from_stage}")
    # ADR-0117：捕获请求身份，在 worker 线程内显式 bind（不依赖 contextvars 继承），
    # 让 scheduler / adapters 通过 identity.uid() 自动拿到分片路径与事件归属。
    owner, tok = identity.uid(), identity.token()

    def _work():
        identity.bind(owner, tok)
        with _worker_lock:
            c = _conn()
            try:
                s = _make_scheduler(c, step_ms=body.step_ms)
                # ADR-0128：参数覆盖只作用于本次 run，不改项目 meta / 不改界面
                s.params_override = body.params or {}
                s.run_project(body.project_id, mode=body.mode,
                              from_stage=body.from_stage,
                              single=body.single)
            except Exception as e:
                make_emitter()({"type": "RunError", "message": str(e),
                                "project_id": body.project_id,
                                "owner_user_id": owner})

    threading.Thread(target=_work, daemon=True).start()
    return {"ok": True, "mode": body.mode, "project_id": body.project_id,
            "message": "流水线已在后台启动，进度经 /ws/progress 推送"}


@router.post("/{job_id}/retry")
def retry_stage(job_id: str):
    conn = _conn()
    identity.assert_job(conn, job_id)
    row = conn.execute("SELECT id FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "job not found")
    owner, tok = identity.uid(), identity.token()

    def _work():
        identity.bind(owner, tok)
        with _worker_lock:
            s = _make_scheduler(_conn())
            s.retry_stage(job_id)

    threading.Thread(target=_work, daemon=True).start()
    return {"ok": True, "job_id": job_id, "message": "已从该 stage 重跑（上游命中缓存零开销）"}


@router.post("/{job_id}/cancel")
def cancel(job_id: str):
    conn = _conn()
    identity.assert_job(conn, job_id)
    if not conn.execute("SELECT id FROM jobs WHERE id=?", (job_id,)).fetchone():
        raise HTTPException(404, "job not found")
    conn.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job_id,))
    conn.commit()
    return {"ok": True, "job_id": job_id, "message": "取消请求已登记，stage 边界生效"}


@router.get("")
def list_jobs(project_id: Optional[str] = None, limit: int = 50):
    conn = _conn()
    if project_id:
        identity.assert_project(conn, project_id)
        rows = conn.execute(
            """SELECT * FROM jobs WHERE project_id=? ORDER BY created_at DESC LIMIT ?""",
            (project_id, limit)).fetchall()
    elif identity.is_multi():
        # 多用户态：按项目归属反查（jobs 表由 scheduler 写入，不带 owner 列）
        rows = conn.execute(
            """SELECT * FROM jobs WHERE project_id IN
                 (SELECT id FROM projects WHERE owner_user_id=?)
                 ORDER BY created_at DESC LIMIT ?""",
            (identity.uid(), limit)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
            (limit,)).fetchall()
    return {"items": [dict(r) for r in rows],
            "stages": list(config.STAGES)}


@router.get("/{job_id}")
def job_status(job_id: str):
    conn = _conn()
    identity.assert_job(conn, job_id)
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
    items = bus.history(job_id)
    if identity.is_multi():
        mine = identity.uid()
        items = [e for e in items
                 if (e.get("owner_user_id") or identity.LOCAL_UID) == mine]
    return {"items": items}


def resume_queued() -> int:
    """ADR-0117：服务器多用户态重启后恢复 queued/generating 任务。

    依据 jobs 表反查项目并按 owner 重新拉起；上游缓存命中零开销。
    单机零配置态由 main.lifespan 判定，不调用本函数 → 零回归。
    """
    conn = _conn()
    rows = conn.execute(
        """SELECT DISTINCT j.project_id AS pid, p.owner_user_id AS owner
             FROM jobs j JOIN projects p ON p.id = j.project_id
             WHERE j.state IN ('queued','generating')""").fetchall()
    n = 0
    for r in rows:
        pid = r["pid"]
        owner = r["owner"] or identity.LOCAL_UID

        def _work(p=pid, o=owner):
            identity.bind(o)
            with _worker_lock:
                try:
                    _make_scheduler(_conn()).run_project(p, mode="normal")
                except Exception as e:
                    make_emitter()({"type": "RunError", "message": str(e),
                                    "project_id": p, "owner_user_id": o})

        threading.Thread(target=_work, daemon=True).start()
        n += 1
    return n
