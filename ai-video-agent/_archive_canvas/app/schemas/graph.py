"""图 CRUD 请求/响应模型。图本体用 dict 透传（schema 由 graph.schema.json 约束）。"""
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class GraphCreate(BaseModel):
    name: str = "未命名画布"
    graph: Optional[Dict[str, Any]] = None      # 完整图 JSON；缺省从 preset 复制
    preset_key: Optional[str] = "default_pipeline"
    is_example: bool = False


class GraphUpdate(BaseModel):
    name: Optional[str] = None
    graph: Optional[Dict[str, Any]] = None      # 整图覆盖保存
    mark_dirty_nodes: List[str] = Field(default_factory=list)


class GraphOut(BaseModel):
    id: str
    name: str
    schema_version: str
    preset_key: Optional[str] = None
    is_example: bool
    created_at: str
    updated_at: str
    graph: Dict[str, Any]


class GraphListOut(BaseModel):
    items: List[GraphOut]


class ImportOut(BaseModel):
    ok: bool
    graph_id: Optional[str] = None
    issues: List[dict] = Field(default_factory=list)
    message: str = ""
