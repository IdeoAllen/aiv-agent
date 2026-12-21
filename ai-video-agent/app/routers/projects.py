"""项目工作台：项目 CRUD + 流水线状态聚合。

一期语义化接口由 jobs.stage 覆盖（/api/jobs），4.0 原路径（/text/douyin 等）
二期经前端 api 层对齐，故此处只做项目与产物回填。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import config, db, identity
from ..services import previews, unpaid
from ..services.example_runner import DISCLAIMER

router = APIRouter(prefix="/api/projects", tags=["projects"])

# 读时降级的产物字段：文件已被清理时不再下发 URL，避免前端拿到必然 404 的地址。
_OUTPUT_KEYS = ("cover_url", "video_url", "preview_url", "audio_url", "srt_url")


def _degrade_outputs(d: dict) -> dict:
    """D7：产物文件缺失 → 对应 URL 置空（不删库，等重新生成时覆盖）。"""
    for key in _OUTPUT_KEYS:
        u = d.get(key)
        if not isinstance(u, str) or not u.startswith("/artifacts/"):
            continue
        path = identity.artifacts_dir() / u[len("/artifacts/"):]
        if not path.is_file():
            d[key] = None
    return d


def _conn():    return db.init()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stamp_owner(conn, pid: str) -> None:
    """ADR-0117：多用户态给新项目写 owner；单机态 no-op（列保持 NULL，SQL 不过滤）。"""
    v = identity.owner_value()
    if v is not None:
        conn.execute("UPDATE projects SET owner_user_id=? WHERE id=?", (v, pid))


class ProjectIn(BaseModel):
    title: str = ""
    douyin_url: str = ""
    source_text: str = ""
    rewritten_text: str = ""
    titles_json: str = "[]"
    topics_json: str = "[]"
    video_type: str = "老板口播"
    persona: str = "智能"
    language: str = "中文"
    voice_id: Optional[str] = None
    avatar_id: Optional[str] = None
    # 真实 ASR 输入（ADR-0007）：相对 data/uploads 的路径
    source_audio: str = ""
    # ADR-0008：剪辑配置（bgm/字幕/封面等）与 auto_publish 开关，JSON 字符串
    meta: str = ""


def _sync_result_backfill(conn, project_id: str) -> None:
    """把各 stage 最新 succeeded 产物的文件路径回填 projects 列。"""
    sets = {}
    for stage, col in (("tts", "voice_id"), ("editor", "video_path"),
                       ("cover", "cover_path"), ("asr", "srt_path")):
        row = conn.execute(
            """SELECT result_json FROM jobs WHERE project_id=? AND stage=?
                   AND state='succeeded' AND result_json IS NOT NULL
                   ORDER BY finished_at DESC LIMIT 1""",
            (project_id, stage)).fetchone()
        if row and row["result_json"]:
            try:
                art = json.loads(row["result_json"])
                val = art.get("payload", {}).get("voice_id") if stage == "tts" \
                    else art.get("files", {}).get(
                        {"editor": "mp4", "cover": "png", "asr": "srt"}[stage])
                if val:
                    sets[col] = val
            except Exception:
                pass
    if sets:
        sql = ", ".join(f"{k}=?" for k in sets)
        conn.execute(f"UPDATE projects SET {sql} WHERE id=?",
                     (*sets.values(), project_id))
        conn.commit()


@router.post("")
def create_project(body: ProjectIn = None):
    conn = _conn()
    b = body or ProjectIn()
    pid = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO projects(id, title, douyin_url, source_text, rewritten_text,
               titles_json, topics_json, video_type, persona, language,
               voice_id, avatar_id, source_audio, meta, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (pid, b.title or "未命名项目", b.douyin_url, b.source_text,
         b.rewritten_text, b.titles_json, b.topics_json, b.video_type,
         b.persona, b.language, b.voice_id, b.avatar_id, b.source_audio,
         b.meta, _now(), _now()))
    _stamp_owner(conn, pid)
    conn.commit()
    return get_project(pid)


@router.get("")
def list_projects(limit: int = 50):
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM projects " + identity.pred_where() +
        " ORDER BY updated_at DESC LIMIT ?",
        identity.args() + (limit,)).fetchall()
    items = []
    for r in rows:
        d = _degrade_outputs(dict(r))
        d["stages"] = _stage_summary(conn, r["id"])
        items.append(d)
    return {"items": items}


@router.get("/{pid}")
def get_project(pid: str):
    conn = _conn()
    identity.assert_project(conn, pid)
    r = conn.execute("SELECT * FROM projects WHERE id=? " + identity.pred_and(),
                     (pid,) + identity.args()).fetchone()
    if not r:
        raise HTTPException(404, "project not found")
    d = _degrade_outputs(dict(r))
    d["stages"] = _stage_summary(conn, pid)
    return d


@router.patch("/{pid}")
def update_project(pid: str, body: ProjectIn):
    conn = _conn()
    identity.assert_project(conn, pid)
    if not conn.execute("SELECT id FROM projects WHERE id=? " + identity.pred_and(),
                        (pid,) + identity.args()).fetchone():
        raise HTTPException(404, "project not found")
    # 只更新请求里实际提交的字段：pydantic 默认值（"" / "[]"）不能回写，
    # 否则前端 save({douyin_url}) 会把 source_text / source_audio 等清空。
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items()
              if v is not None}
    if fields:
        fields["updated_at"] = _now()
        sql = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE projects SET {sql} WHERE id=?",
                     (*fields.values(), pid))
        conn.commit()
    return get_project(pid)


@router.delete("/{pid}")
def delete_project(pid: str):
    """ADR-0104（owner 拍板「二次确认 + 备份」）：先把项目行与该项目的
    jobs / publishes 备份成 JSON，再按原口径清库。备份落 data/project_backups/，
    前端二次确认弹层之后才会调用本接口；不新增表、不改 8-stage 契约。"""
    conn = _conn()
    identity.assert_project(conn, pid)
    row = conn.execute("SELECT * FROM projects WHERE id=? " + identity.pred_and(),
                       (pid,) + identity.args()).fetchone()
    if not row:
        raise HTTPException(404, "project not found")
    backup = ""
    try:
        bdir = identity.project_backups_dir()
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = bdir / f"{pid}_{stamp}.json"
        payload = {
            "project": dict(row),
            "jobs": [dict(x) for x in conn.execute(
                "SELECT * FROM jobs WHERE project_id=?", (pid,)).fetchall()],
            "publishes": [dict(x) for x in conn.execute(
                "SELECT * FROM publishes WHERE project_id=?", (pid,)).fetchall()],
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2,
                                    default=str), encoding="utf-8")
        backup = str(path)
    except Exception:
        backup = ""
    conn.execute("DELETE FROM jobs WHERE project_id=?", (pid,))
    conn.execute("DELETE FROM publishes WHERE project_id=?", (pid,))
    conn.execute("DELETE FROM projects WHERE id=?", (pid,))
    conn.commit()
    return {"ok": True, "backup": backup}


@router.post("/{pid}/duplicate")
def duplicate_project(pid: str):
    """ADR-0104：按原列复制一行项目（新 id、标题加「（副本）」）。
    不复制 jobs / publishes —— 产物按 URL 引用共享，二次编辑各自真重跑
    会生成新产物；不新增表 / 字段 / 引擎，沿用 projects 现有列。"""
    conn = _conn()
    identity.assert_project(conn, pid)
    r = conn.execute("SELECT * FROM projects WHERE id=? " + identity.pred_and(),
                     (pid,) + identity.args()).fetchone()
    if not r:
        raise HTTPException(404, "project not found")
    d = dict(r)
    new_id = str(uuid.uuid4())
    now = _now()
    cols = ["id"]
    vals: list = [new_id]
    for k, v in d.items():
        if k in ("id", "created_at", "updated_at"):
            continue
        cols.append(k)
        vals.append(f"{v or '未命名项目'}（副本）" if k == "title" else v)
    cols += ["created_at", "updated_at"]
    vals += [now, now]
    conn.execute(
        f"INSERT INTO projects({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
        tuple(vals))
    conn.commit()
    return get_project(new_id)


@router.post("/example")
def create_example_project():
    """一键创建离线示例项目（配合 /api/jobs mode=example 零网络回放）。"""
    conn = _conn()
    pid = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO projects(id, title, source_text, is_example, meta,
               video_type, persona, language, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (pid, "默认管线示例（离线示意）", "这是一段离线示例口播文案，用于演示，"
         "不是模型生成结果。", 1,
         json.dumps({"disclaimer": DISCLAIMER}, ensure_ascii=False),
         "老板口播", "智能", "中文", _now(), _now()))
    _stamp_owner(conn, pid)
    conn.commit()
    return get_project(pid)


def _stage_summary(conn, project_id: str) -> list:
    out = []
    for stage in config.STAGES:
        row = conn.execute(
            """SELECT state, percent, profile_source, provider, cache_hit,
                   error_code, upstream_dirty, updated_rowid FROM (
                   SELECT state, percent, profile_source, provider, cache_hit,
                       error_code, upstream_dirty,
                       rowid AS updated_rowid FROM jobs
                    WHERE project_id=? AND stage=?
                    ORDER BY created_at DESC LIMIT 1)""",
            (project_id, stage)).fetchone()
        if row:
            d = dict(row)
            d.pop("updated_rowid", None)
        else:
            d = {"state": "not_started", "percent": None, "profile_source": None,
                 "provider": None, "cache_hit": 0, "error_code": None,
                 "upstream_dirty": 0}
        d["stage"] = stage
        out.append(d)
    return out


@router.get("/{pid}/download-link/{kind}")
def download_link(pid: str, kind: str):
    """付费后签发一次性下载短链；未结清直接 402。"""
    conn = _conn()
    identity.assert_project(conn, pid)
    unpaid.assert_settled(conn, identity.uid(), pid, "下载")
    return previews.create_grant(conn, identity.uid(), pid, kind)


@router.get("/{pid}/download/{kind}")
def download_output(pid: str, kind: str):
    """受控下载：先验「先做后付」是否结清，再返回产物文件。

    前端不再直接用 /artifacts 直链下载成片，避免未付费绕过。
    """
    conn = _conn()
    identity.assert_project(conn, pid)
    row = conn.execute("SELECT * FROM projects WHERE id=? " + identity.pred_and(),
                       (pid,) + identity.args()).fetchone()
    if not row:
        raise HTTPException(404, "project not found")
    unpaid.assert_settled(conn, identity.uid(), pid, "下载")
    col = {"video": "video_url", "cover": "cover_url",
           "audio": "audio_url", "srt": "srt_url"}.get(kind)
    if not col:
        raise HTTPException(400, "不支持的下载类型")
    url = row[col] or ""
    if not url.startswith("/artifacts/"):
        raise HTTPException(404, "该产物尚未生成")
    path = identity.artifacts_dir() / url[len("/artifacts/"):]
    if not path.is_file():
        raise HTTPException(404, "产物文件已被清理，请重新生成")
    names = {"video": "成片.mp4", "cover": "封面.png",
             "audio": "口播音频.wav", "srt": "字幕.srt"}
    return FileResponse(str(path), filename=names[kind])
