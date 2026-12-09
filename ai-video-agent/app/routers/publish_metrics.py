"""双闭环 P2 · 末端发布结果与效果指标 API（ADR-0038）。

设计依据：docs/双闭环缺口专项设计_20261127.md 第七节（P2-a 手动录入 /
P2-b CSV 导入 / v_benchmark 对标）。**界面零新增**：4.0 复刻对象没有
「效果回填」界面，本模块只提供后端 API，不在 Step5 自创任何控件。

红线（历史验收事故）：
  - 所有写路由必填字段完整校验，空 body / 空文本一律 400；
  - 写路由一律「零请求静态核对」（/openapi.json + 源码装饰器），
    绝不对其发空 body 写探测；
  - 不发任何网络请求，CSV 不覆盖已有快照。
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import db, identity
from ..services import publish_store

router = APIRouter(prefix="/api/publish-metrics", tags=["publish-metrics"])


def _conn():
    return db.init()


class MetricIn(BaseModel):
    project_id: str
    platform: str
    publish_id: str = ""
    snapshot_at: str = ""
    source: str = "manual"
    note: str = ""
    views: Optional[int] = None
    likes: Optional[int] = None
    shares: Optional[int] = None
    comments: Optional[int] = None
    favorites: Optional[int] = None
    followers_delta: Optional[int] = None


class CsvIn(BaseModel):
    csv_text: str
    commit: bool = False        # False = 仅预览校验，不写库


@router.get("/health")
def health():
    """只读：表/视图就绪 + 落库量（零请求静态核对依据）。"""
    r = publish_store.health(_conn())
    r.update({"phase": "P2",
              "note": "P2 只启用 publishes/publish_metrics/v_benchmark；"
                      "界面零新增，4.0 无效果回收界面，不自创"})
    return r


@router.get("/publishes")
def publishes(project_id: str = "", limit: int = 200):
    """只读：发布结果（逐平台一行，按 4.0 publish(C) 语义）。"""
    conn = _conn()
    if project_id:
        identity.assert_project(conn, project_id)
    return {"items": publish_store.list_publishes(
        conn, project_id=project_id, limit=limit)}


@router.get("/list")
def list_metrics(project_id: str = "", platform: str = "", limit: int = 200):
    """只读：效果指标快照时间序列。"""
    conn = _conn()
    if project_id:
        identity.assert_project(conn, project_id)
    return {"items": publish_store.list_metrics(
        conn, project_id=project_id, platform=platform, limit=limit)}


@router.get("/benchmark")
def benchmark(limit: int = 100):
    """只读：对标视图（钩子/情绪/时长 → 播放互动）。空结果合法，不伪造。"""
    return {"items": publish_store.benchmark(_conn(), limit)}


@router.post("/record")
def record(m: MetricIn):
    """P2-a 手动录入一条效果快照。必填 project_id/platform + 至少一个
    有效非负整数指标；唯一键防覆盖，重复/全空返回 422 说明原因。
    """
    if not m.project_id.strip() or not m.platform.strip():
        raise HTTPException(400, "project_id 与 platform 必填")
    vals = {k: getattr(m, k) for k in publish_store.METRIC_COLS}
    if all(v is None for v in vals.values()):
        raise HTTPException(400, "至少填写一个有效指标值")
    conn = _conn()
    identity.assert_project(conn, m.project_id.strip())
    mid = publish_store.insert_metric(
        conn, project_id=m.project_id.strip(), platform=m.platform.strip(),
        values=vals, publish_id=m.publish_id, snapshot_at=m.snapshot_at,
        source=m.source or "manual", note=m.note)
    if not mid:
        raise HTTPException(422, "该快照已存在或指标值非法，未覆盖已有数据")
    conn.commit()
    return {"ok": True, "id": mid, "note": "快照已录入，未覆盖任何已有数据"}


@router.post("/import")
def import_csv(c: CsvIn):
    """P2-b CSV 批量导入。commit=false 仅预览校验（不写库）；
    commit=true 才写入，且不覆盖任何已有快照。
    """
    if not c.csv_text.strip():
        raise HTTPException(400, "csv_text 必填")
    conn = _conn()
    if not c.commit:
        parsed = publish_store.parse_csv(c.csv_text)
        return {"ok": not parsed["errors"], "preview": True,
                "rows": parsed["rows"], "errors": parsed["errors"],
                "columns": parsed["columns"],
                "note": "预览未写库；确认后以 commit=true 提交"}
    r = publish_store.import_csv(conn, c.csv_text)
    conn.commit()
    return {"ok": r["inserted"] > 0, "preview": False, **r,
            "note": "已跳过重复快照，未覆盖任何已有数据"}
