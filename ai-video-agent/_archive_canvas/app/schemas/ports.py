"""端口类型契约（与 adapters/contracts/node_ports.schema.json 对齐）。"""
from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel


class PortType(str, Enum):
    text = "text"
    srt = "srt"
    json = "json"
    audio = "audio"
    video = "video"
    image = "image"
    url = "url"
    any = "any"


class Port(BaseModel):
    id: str
    type: PortType
    required: bool = False
    multiple: bool = False
    display: str = ""


class NodeDefOut(BaseModel):
    type: str
    category: str
    label: str
    icon: str = ""
    color: str = ""
    multiInstance: bool = True
    defaultProfile: str = "local"
    defaultProvider: Optional[str] = None
    defaults: Dict = {}
    ports: Dict[str, List[Port]]


class NodeDefsOut(BaseModel):
    items: Dict[str, NodeDefOut]
    portTypeColors: Dict[str, str]
    edgePalette: List[str]
