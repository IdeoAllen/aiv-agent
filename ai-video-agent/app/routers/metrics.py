"""双闭环 · 数据闭环只读查询 API（P0 / ADR-0029）。

全部为 GET 只读；本模块不提供任何写路由，从根上杜绝「空 body 写探测」
历史验收事故红线。P1/P2 的写接口另行设计，不在此暴露。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .. import config, db, identity
from ..services import metrics_store

router = APIRouter(prefix="/api/metrics", tags=["metrics"])


def _conn():
    return db.init()


@router.get("/health")
def health():
    """表与视图是否就绪 + 当前落库量（零请求静态核对依据）。"""
    r = metrics_store.health(_conn())
    r.update({"phase": "P0",
              "note": "P0 只启用 stage_metrics；其余表已建未写入，如实登记"})
    return r


@router.get("/summary")
def summary():
    return metrics_store.summary(_conn())


@router.get("/benchmark")
def benchmark(limit: int = 100):
    """对标视图（P2 数据）。空结果是合法状态，不伪造。"""
    return {"items": metrics_store.benchmark(_conn(), limit)}


@router.get("/stages/{stage}")
def stage(stage: str, limit: int = 50):
    if stage not in config.STAGES:
        raise HTTPException(404, "unknown stage")
    return {"stage": stage,
            "items": metrics_store.query_stage(_conn(), stage, limit)}


@router.get("/projects/{pid}")
def project(pid: str):
    conn = _conn()
    identity.assert_project(conn, pid)
    if not conn.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
        raise HTTPException(404, "project not found")
    return {"project_id": pid,
            "coverage": metrics_store.stage_coverage(conn, pid),
            "items": metrics_store.list_project_metrics(conn, pid)}
