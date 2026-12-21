"""【已弃用 · 未挂载】早期 DB 登记链路（voices/avatars 表 + 素材上传）。

音色/形象的唯一业务真源是 media_state（``app/routers/media.py``，
``/api/media/voices``、``/api/media/avatars``）；前端与编排层一律走该链路。
本文件路由已在 main.py 下线，仅保留源码留档可回退；voices/avatars 两张
SQLite 表的 DDL 与 owner 迁移暂不拆除，避免迁移脚本断裂。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

from .. import config, db, identity

router = APIRouter(prefix="/api", tags=["assets"])

_ALLOWED_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a",
                ".png", ".jpg", ".jpeg", ".webp",
                ".mp4", ".mov", ".txt", ".srt"}


def _conn():
    return db.init()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stamp_owner(conn, table: str, rid: str) -> None:
    """ADR-0117：多用户态给新建音色/形象写 owner；单机态 no-op。"""
    v = identity.owner_value()
    if v is not None:
        assert table in ("voices", "avatars")
        conn.execute(f"UPDATE {table} SET owner_user_id=? WHERE id=?", (v, rid))


def _save_upload(file: UploadFile, subdir: str) -> str:
    ext = Path(file.filename or "").suffix.lower()
    if ext not in _ALLOWED_EXT:
        raise HTTPException(400, f"不支持的文件类型：{ext}")
    d = identity.uploads_dir() / subdir
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{uuid.uuid4().hex[:12]}{ext}"
    p.write_bytes(file.file.read())
    return str(p)


# ---------- 音色 voices ----------

class VoiceIn(BaseModel):
    name: str
    cloud_voice_ref: Optional[str] = None    # JSON {"provider","voice_id"}
    is_default: int = 0


@router.get("/voices")
def list_voices():
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM voices " + identity.pred_where() +
        " ORDER BY is_default DESC, created_at", identity.args()).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/voices")
def create_voice(body: VoiceIn,
                 sample: Optional[UploadFile] = File(None)):
    conn = _conn()
    vid = str(uuid.uuid4())
    sample_path = _save_upload(sample, "voices") if sample else None
    if body.is_default:
        conn.execute("UPDATE voices SET is_default=0 " + identity.pred_where(),
                     identity.args())
    conn.execute(
        """INSERT INTO voices(id, name, cloud_voice_ref, sample_path,
               is_default, created_at) VALUES (?,?,?,?,?,?)""",
        (vid, body.name, body.cloud_voice_ref, sample_path,
         body.is_default, _now()))
    _stamp_owner(conn, "voices", vid)
    conn.commit()
    return {"ok": True, "id": vid,
            "note": "参考音频已登记；RVC 声音克隆训练非即时，二期接入" if sample
                    else "音色已登记"}


@router.delete("/voices/{vid}")
def delete_voice(vid: str):
    conn = _conn()
    if not conn.execute("SELECT id FROM voices WHERE id=? " + identity.pred_and(),
                        (vid,) + identity.args()).fetchone():
        raise HTTPException(404, "voice not found")
    conn.execute("DELETE FROM voices WHERE id=? " + identity.pred_and(),
                 (vid,) + identity.args())
    conn.commit()
    return {"ok": True}


@router.post("/voices/{vid}/default")
def set_default_voice(vid: str):
    conn = _conn()
    if not conn.execute("SELECT id FROM voices WHERE id=? " + identity.pred_and(),
                        (vid,) + identity.args()).fetchone():
        raise HTTPException(404, "voice not found")
    conn.execute("UPDATE voices SET is_default=0 " + identity.pred_where(),
                 identity.args())
    conn.execute("UPDATE voices SET is_default=1 WHERE id=? " + identity.pred_and(),
                 (vid,) + identity.args())
    conn.commit()
    return {"ok": True}


# ---------- 数字人 avatars ----------

class AvatarIn(BaseModel):
    name: str
    engine: str = "musetalk"       # musetalk | h3 | echomimic | cloud
    is_default: int = 0


@router.get("/avatars")
def list_avatars():
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM avatars " + identity.pred_where() +
        " ORDER BY is_default DESC, created_at", identity.args()).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/avatars")
def create_avatar(body: AvatarIn,
                  photo: Optional[UploadFile] = File(None),
                  video: Optional[UploadFile] = File(None)):
    conn = _conn()
    aid = str(uuid.uuid4())
    photo_path = _save_upload(photo, "avatars") if photo else None
    video_path = _save_upload(video, "avatars") if video else None
    if body.is_default:
        conn.execute("UPDATE avatars SET is_default=0 " + identity.pred_where(),
                     identity.args())
    conn.execute(
        """INSERT INTO avatars(id, name, source_video_path, photo_path,
               engine, is_default, created_at) VALUES (?,?,?,?,?,?,?)""",
        (aid, body.name, video_path, photo_path, body.engine,
         body.is_default, _now()))
    _stamp_owner(conn, "avatars", aid)
    conn.commit()
    return {"ok": True, "id": aid,
            "note": "形象已登记；真实数字人训练/导入二期接入"}


@router.delete("/avatars/{aid}")
def delete_avatar(aid: str):
    conn = _conn()
    if not conn.execute("SELECT id FROM avatars WHERE id=? " + identity.pred_and(),
                        (aid,) + identity.args()).fetchone():
        raise HTTPException(404, "avatar not found")
    conn.execute("DELETE FROM avatars WHERE id=? " + identity.pred_and(),
                 (aid,) + identity.args())
    conn.commit()
    return {"ok": True}


@router.post("/avatars/{aid}/default")
def set_default_avatar(aid: str):
    conn = _conn()
    if not conn.execute("SELECT id FROM avatars WHERE id=? " + identity.pred_and(),
                        (aid,) + identity.args()).fetchone():
        raise HTTPException(404, "avatar not found")
    conn.execute("UPDATE avatars SET is_default=0 " + identity.pred_where(),
                 identity.args())
    conn.execute("UPDATE avatars SET is_default=1 WHERE id=? " + identity.pred_and(),
                 (aid,) + identity.args())
    conn.commit()
    return {"ok": True}


# ---------- 素材库 assets ----------

@router.get("/assets")
def list_assets(kind: Optional[str] = None):
    """素材库 = 用户主动上传的输入素材（uploads/assets/），仅此一处。

    归类定版（ADR-0003）：uploads/voices/ 与 uploads/avatars/ 下的样本属
    「资产登记」，不作为素材展示；项目产出 Artifacts 归项目详情/运行记录。
    """
    items = []
    root = identity.uploads_dir() / "assets"
    if root.exists():
        kind_by_ext = {".wav": "audio", ".mp3": "audio", ".flac": "audio",
                       ".ogg": "audio", ".m4a": "audio",
                       ".png": "image", ".jpg": "image", ".jpeg": "image",
                       ".webp": "image",
                       ".mp4": "video", ".mov": "video",
                       ".txt": "text", ".srt": "text"}
        for p in sorted(root.rglob("*")):
            if p.is_file():
                k = kind_by_ext.get(p.suffix.lower())
                if k and (kind is None or k == kind):
                    items.append({"path": str(p), "name": p.name,
                                  "kind": k, "size": p.stat().st_size})
    return {"items": items}


@router.post("/assets/upload")
def upload_asset(file: UploadFile = File(...)):
    path = _save_upload(file, "assets")
    return {"ok": True, "path": path, "name": Path(path).name}
