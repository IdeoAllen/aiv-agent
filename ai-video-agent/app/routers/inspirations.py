"""双闭环 P1 · 输入端爆款拆解 API（ADR-0030）。

设计依据：docs/双闭环缺口专项设计_20261127.md 第五节（5.4）。
独立前缀 /api/inspirations，不进 /classic，不塞进 8 环节链。

合规红线（本地零网络拆解）：
  - source_url 仅登记，不请求、不解析、不抓取、不绕过反爬；
  - 引擎不 import 任何网络库，写路由全程零对外调用；
  - raw_text 必填校验 + input_kind 白名单，空 body / 空文本一律 400，
    绝不静默造数据，也不触发任何下游生产链路。
写路由一律「零请求静态核对」（/openapi.json + 源码装饰器），禁止空 body 探测。
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from adapters.local import inspiration_engine
from .. import db, identity
from ..services import inspiration_store

router = APIRouter(prefix="/api/inspirations", tags=["inspirations"])


def _conn():
    return db.init()


class InspirationIn(BaseModel):
    project_id: str = ""
    source_url: str = ""            # 仅来源登记，不解析
    source_platform: str = ""
    input_kind: str = "share_text"  # share_text | outline | local_media
    raw_text: str = ""              # 用户粘贴的文本；必填，空则 400


class InspirationPatch(BaseModel):
    raw_excerpt: Optional[str] = None
    hook_type: Optional[str] = None
    hook_text: Optional[str] = None
    structure_json: Optional[Any] = None
    pacing_json: Optional[Any] = None
    emotion: Optional[str] = None
    keywords_json: Optional[Any] = None
    duration_sec: Optional[float] = None
    highlight_json: Optional[Any] = None
    reusable_template: Optional[str] = None


@router.get("/health")
def health():
    """只读：表/列就绪、落库量、回连项目数（零请求静态核对依据）。"""
    r = inspiration_store.health(_conn())
    r.update({"phase": "P1",
              "note": "P1 只启用 inspirations；链接仅登记，不解析、不抓取"})
    return r


@router.post("")
def create(body: InspirationIn):
    """本地规则拆解 → 落 inspirations → 回连 projects.inspiration_id。"""
    raw = (body.raw_text or "").strip()
    if not raw:
        raise HTTPException(400, "拆解输入为空：请粘贴对标内容要点或自己整理的大纲")
    if body.input_kind not in inspiration_engine.INPUT_KINDS:
        raise HTTPException(400, "unknown input_kind")
    if len(body.source_url) > 500:
        raise HTTPException(400, "source_url 过长")
    try:
        analyzed = inspiration_engine.analyze(
            raw, input_kind=body.input_kind,
            source_url=body.source_url,
            source_platform=body.source_platform)
    except ValueError as e:
        raise HTTPException(400, str(e))
    conn = _conn()
    if (body.project_id or "").strip():
        identity.assert_project(conn, body.project_id.strip())
    row = inspiration_store.create(conn, analyzed=analyzed,
                                   project_id=body.project_id or "")
    return {"id": row["id"], "record": row,
            "suggestions": analyzed["suggestions"],
            "note": "链接仅作来源登记；不解析平台、不存第三方全文"}


@router.get("")
def list_items(project_id: str = "", limit: int = 50):
    conn = _conn()
    if project_id:
        identity.assert_project(conn, project_id)
    return {"items": inspiration_store.list_for_project(conn, project_id, limit)}


@router.get("/{iid}")
def get_item(iid: str):
    conn = _conn()
    identity.assert_inspiration(conn, iid)
    row = inspiration_store.get(conn, iid)
    if not row:
        raise HTTPException(404, "inspiration not found")
    return row


@router.patch("/{iid}")
def patch_item(iid: str, body: InspirationPatch):
    conn = _conn()
    identity.assert_inspiration(conn, iid)
    if not inspiration_store.get(conn, iid):
        raise HTTPException(404, "inspiration not found")
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(400, "没有可修订的字段")
    return inspiration_store.patch(conn, iid, fields)
