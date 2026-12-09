"""双闭环业务环 · 对标再拆解回收 API（ADR-0040）。

独立前缀 /api/recycle，不进 /classic、不塞进 8 环节链、界面零新增。
消费已有 v_benchmark / inspirations / projects / publish_metrics 真实落库数据，
把「发布回流 → 再拆解 → 下一轮生产」补成可调用、可追溯、幂等的闭环动作。

合规红线（与 ADR-0030 / ADR-0038 一致）：
  - 读路由全 GET，写路由仅 POST /run 且必须带 source_project_id；
  - 空 body / 缺必填 / 榜单为空 / 源项目无拆解一律 400/404，绝不静默造数据；
  - 不自动在出片链路旁路执行（避免真实改写历史数据），由调用方显式触发；
  - 写路由一律「零请求静态核对」（/openapi.json + 源码装饰器），禁止空 body 探测。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import db, identity
from ..services import recycle_store

router = APIRouter(prefix="/api/recycle", tags=["recycle"])


def _conn():
    return db.init()


class RecycleIn(BaseModel):
    # 必填：只从真实对标榜内的项目回收，杜绝任意项目被误触发
    source_project_id: str = ""
    platform: str = ""              # 可选：限定榜单平台
    min_snapshots: int = 1          # 可选：最少效果快照数（默认 1）
    title_prefix: str = "再生产"     # 可选：新项目标题前缀


@router.get("/health")
def health():
    """只读：表就绪、回收数、可回收榜首数。"""
    return recycle_store.health(_conn())


@router.get("/leaderboard")
def leaderboard(min_snapshots: int = 1, platform: str = "", limit: int = 20):
    """只读：真实对标榜（过滤无效果快照的行，不造榜首）。"""
    return {"items": recycle_store.leaderboard(
        _conn(), min_snapshots=min_snapshots, platform=platform, limit=limit)}


@router.get("/list")
def list_recycles(limit: int = 50):
    """只读：回收历史（可追溯来源榜首 → 新项目）。"""
    return {"items": recycle_store.list_recycles(_conn(), limit=limit)}


@router.post("/run")
def run(body: RecycleIn = None):
    """写：对标榜首 → 继承拆解特征 → 生成下一轮生产起点。

    幂等：同一批效果快照（dedupe_key）只建一次新项目，重复调用复用原记录。
    """
    b = body if isinstance(body, RecycleIn) else RecycleIn()
    if not (b.source_project_id or "").strip():
        raise HTTPException(400, "缺少必填 source_project_id：请指定对标榜内的源项目")
    if b.min_snapshots < 1 or b.min_snapshots > 1000:
        raise HTTPException(400, "min_snapshots 超出范围 1~1000")
    if len(b.title_prefix) > 40:
        raise HTTPException(400, "title_prefix 过长")
    conn = _conn()
    identity.assert_project(conn, b.source_project_id.strip())
    try:
        return recycle_store.recycle(
            conn, source_project_id=b.source_project_id,
            platform=b.platform, min_snapshots=b.min_snapshots,
            title_prefix=b.title_prefix)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))
