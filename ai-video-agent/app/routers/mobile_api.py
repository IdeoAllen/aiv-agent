"""移动端成片库 API（owner 2026-12-12 需求 #5）。

独立前缀 /api/mobile，与桌面 5 步向导解耦：
  POST   /api/mobile/batches            创建成片库（链接/关键词 → N 条草稿）
  GET    /api/mobile/batches            我的成片库列表（含各状态计数）
  GET    /api/mobile/batches/{id}/items 某成片库的条目列表
  GET    /api/mobile/items/{id}         单条目详情（生成状态/成片路径）
一键生成 / 删除在后续路由扩展（联动扣条）。
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import db, identity
from ..services import mobile_drafts, points, sale_tiers
from ..services.events import make_emitter
# 与桌面 /api/jobs 共享同一把单 worker 锁，保证 GPU/云任务全局串行；
# 复用同一套 scheduler 构造（Key 预检 / 事件发射器），不另起炉灶。
from .jobs import _make_scheduler, _worker_lock

router = APIRouter(prefix="/api/mobile", tags=["mobile"])


def _conn():
    return db.init()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _owner() -> str:
    v = identity.owner_value()
    return v if v is not None else ""


def _row_to_dict(row) -> dict:
    return {k: row[k] for k in row.keys()} if row is not None else {}


class BatchIn(BaseModel):
    source: str = ""        # 粘贴的链接文本 或 关键词
    kind: str = "keyword"   # keyword | link
    count: int = 5
    name: str = ""


class GenerateIn(BaseModel):
    voice_id: Optional[str] = None
    avatar_id: Optional[str] = None
    tier_code: str = "ordinary"


@router.post("/batches")
def create_batch(body: BatchIn):
    src = (body.source or "").strip()
    if not src:
        raise HTTPException(400, "请输入链接内容或关键词")
    kind = body.kind if body.kind in ("keyword", "link") else "keyword"
    count = max(1, min(int(body.count), 20))
    conn = _conn()
    bid = str(uuid.uuid4())
    now = _now()
    name = (body.name or "").strip() or (src[:16] + ("…" if len(src) > 16 else ""))
    conn.execute(
        """INSERT INTO mobile_batches(id, owner_user_id, name, source_kind,
               source_text, item_count, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (bid, _owner() or None, name, kind, src, 0, now, now))

    # 生成草稿（云端 LLM）；未配 Key 时改用「标注示意」草稿，其他失败仍明确报错。
    placeholder = False
    try:
        drafts = mobile_drafts.generate_drafts(src, count)
    except mobile_drafts.DraftError as e:
        if getattr(e, "code", "") == "no_key":
            drafts = mobile_drafts.placeholder_drafts(src, count)
            placeholder = True
        else:
            conn.execute("DELETE FROM mobile_batches WHERE id=?", (bid,))
            conn.commit()
            raise HTTPException(400, str(e))
    except Exception as e:
        conn.execute("DELETE FROM mobile_batches WHERE id=?", (bid,))
        conn.commit()
        raise HTTPException(503, f"草稿生成服务不可用：{str(e)[:200]}")

    items = []
    for d in drafts:
        iid = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO mobile_items(id, batch_id, owner_user_id, title,
                   script, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (iid, bid, _owner() or None, d["title"], d["script"],
             "pending", now, now))
        items.append({"id": iid, "title": d["title"], "script": d["script"],
                      "status": "pending", "video_path": None})
    conn.execute(
        "UPDATE mobile_batches SET item_count=?, updated_at=? WHERE id=?",
        (len(items), now, bid))
    conn.commit()
    return {"batch": {"id": bid, "name": name, "source_kind": kind,
                      "source_text": src, "item_count": len(items),
                      "placeholder": placeholder, "created_at": now},
            "items": items}


@router.get("/batches")
def list_batches(limit: int = 50):
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM mobile_batches " + identity.pred_where() +
        " ORDER BY created_at DESC LIMIT ?",
        identity.args() + (limit,)).fetchall()
    out = []
    for r in rows:
        d = _row_to_dict(r)
        d["counts"] = _item_counts(conn, r["id"])
        out.append(d)
    return {"items": out}


def _item_counts(conn, batch_id: str) -> dict:
    counts = {"pending": 0, "generating": 0, "done": 0, "failed": 0}
    for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM mobile_items WHERE batch_id=? "
            "GROUP BY status", (batch_id,)).fetchall():
        st = row["status"]
        if st in counts:
            counts[st] = row["n"]
    return counts


@router.get("/batches/{bid}/items")
def list_items(bid: str):
    conn = _conn()
    _assert_batch(conn, bid)
    rows = conn.execute(
        "SELECT * FROM mobile_items WHERE batch_id=? " + identity.pred_and() +
        " ORDER BY created_at ASC", (bid,) + identity.args()).fetchall()
    out = []
    for r in rows:
        d = _row_to_dict(r)
        d.update(_item_status(conn, r))
        out.append(d)
    return {"items": out}


@router.get("/items/{iid}")
def get_item(iid: str):
    conn = _conn()
    r = conn.execute(
        "SELECT * FROM mobile_items WHERE id=? " + identity.pred_and(),
        (iid,) + identity.args()).fetchone()
    if not r:
        raise HTTPException(404, "item not found")
    d = _row_to_dict(r)
    d.update(_item_status(conn, r))
    return d


def _assert_batch(conn, bid: str) -> None:
    r = conn.execute(
        "SELECT id FROM mobile_batches WHERE id=? " + identity.pred_and(),
        (bid,) + identity.args()).fetchone()
    if not r:
        raise HTTPException(404, "batch not found")


# ---------------------------------------------------------------------------
# 一键生成 / 批量 / 状态派生 / 查看视频（联动 Task 3 扣条）
# ---------------------------------------------------------------------------

def _assert_item(conn, iid: str):
    r = conn.execute(
        "SELECT * FROM mobile_items WHERE id=? " + identity.pred_and(),
        (iid,) + identity.args()).fetchone()
    if not r:
        raise HTTPException(404, "item not found")
    return r


def _resolve_video(conn, project_id: str) -> str:
    """从 editor 成功 job 的 result_json.files.mp4 取成片绝对路径。"""
    row = conn.execute(
        """SELECT result_json FROM jobs WHERE project_id=? AND stage='editor'
               AND state='succeeded' AND result_json IS NOT NULL
           ORDER BY finished_at DESC LIMIT 1""", (project_id,)).fetchone()
    if row:
        try:
            art = json.loads(row["result_json"] or "{}")
            mp = str((art.get("files") or {}).get("mp4") or "").strip()
            if mp:
                p = Path(mp)
                if not p.is_file() and mp.startswith("/"):
                    # 云端/移动端 result_json 存的是 /artifacts/... URL，需按媒体根目录还原
                    try:
                        from adapters.local import video_fx
                        r = video_fx.resolve_media(mp)
                        if r:
                            p = Path(r)
                    except Exception:
                        pass
                if p.is_file():
                    return str(p)
        except Exception:
            pass
    p = conn.execute("SELECT video_path FROM projects WHERE id=?",
                     (project_id,)).fetchone()
    if p and p["video_path"] and Path(p["video_path"]).is_file():
        return str(p["video_path"])
    return ""


def _latest_jobs(conn, project_id: str) -> dict:
    rows = conn.execute(
        """SELECT stage, state, error_code, error_message FROM jobs
           WHERE project_id=? AND COALESCE(mode,'normal')='normal'
           ORDER BY created_at DESC""", (project_id,)).fetchall()
    latest = {}
    for r in rows:
        latest.setdefault(r["stage"], r)
    return latest


def _item_status(conn, row) -> dict:
    """从 jobs 派生 item 实时状态；变化时回写 mobile_items（列表/详情一致）。"""
    pid = row["project_id"]
    base = {"status": row["status"], "video_path": row["video_path"],
            "video_url": None, "error": row["error"]}
    if not pid:
        return base
    latest = _latest_jobs(conn, pid)
    failed = [j for j in latest.values()
              if j["state"] == "failed"
              and (j["error_code"] or "") != "SUPERSEDED"]
    pub = latest.get("publisher")
    done = bool(pub and pub["state"] == "succeeded")
    active = any(j["state"] in ("queued", "generating") for j in latest.values())
    if failed and not done:
        status = "failed"
        err = (failed[0]["error_message"] or failed[0]["error_code"]
               or "生成失败")
    elif done:
        status = "done"
        err = None
    elif active:
        status = "generating"
        err = None
    else:
        status = row["status"]
        err = row["error"]
    video_url = None
    video_path = row["video_path"]
    if status == "done":
        mp = _resolve_video(conn, pid)
        if mp:
            video_path = mp
            video_url = f"/api/mobile/items/{row['id']}/video"
    if (status != row["status"] or video_path != row["video_path"]
            or (err or "") != (row["error"] or "")):
        conn.execute(
            "UPDATE mobile_items SET status=?, video_path=?, error=?, "
            "updated_at=? WHERE id=?",
            (status, video_path, err, _now(), row["id"]))
        conn.commit()
    return {"status": status, "video_path": video_path,
            "video_url": video_url, "error": err}


def _media_selection(body: Optional[GenerateIn]) -> dict:
    """解析当前用户素材；缺省优先用户上传项，显式空串才用系统默认。"""
    from .media import current_state

    # 未选时用效果最好的默认项：高清形象 + 本人复刻音色（见
    # media.preferred_state 的排序口径），而不是素材库原始顺序第一条。
    # 用 current_state：新用户没进过素材页也能拿到播种后的完整素材。
    st = current_state()
    selected = {}
    specs = (
        ("avatar_id", "avatars", "形象",
         lambda x: bool(x.get("video"))),
        ("voice_id", "voices", "声音",
         lambda x: bool(x.get("url") or x.get("sample") or x.get("voice_id"))),
    )
    for field, bucket, label, usable in specs:
        entries = [x for x in (st.get(bucket) or [])
                   if isinstance(x, dict) and x.get("id") and usable(x)]
        requested = getattr(body, field) if body is not None else None
        if requested is None:
            prefix = "avatar-u-" if field == "avatar_id" else "voice-u-"
            chosen = next((x for x in entries
                           if str(x["id"]).startswith(prefix)), None)
            chosen = chosen or (entries[0] if entries else None)
            selected[field] = str(chosen["id"]) if chosen else None
            continue
        ref = requested.strip()
        if not ref:
            selected[field] = None
            continue
        chosen = next((x for x in entries
                       if str(x.get("id") or "") == ref
                       or (field == "voice_id"
                           and str(x.get("voice_id") or "") == ref)), None)
        if not chosen:
            raise HTTPException(400, f"所选{label}不存在或已删除，请重新选择")
        selected[field] = str(chosen.get("id") or ref)
    return selected


def _create_project_for_item(conn, item_row, voice_id=None, avatar_id=None,
                             tier_code="ordinary") -> str:
    """为条目建一个可从 tts 起跑的项目，并透传本条目的声音、形象与档位。"""
    pid = str(uuid.uuid4())
    now = _now()
    script = str(item_row["script"] or "")
    title = str(item_row["title"] or "未命名")
    conn.execute(
        """INSERT INTO projects(id, title, douyin_url, source_text, rewritten_text,
               titles_json, topics_json, video_type, persona, language,
               voice_id, avatar_id, source_audio, meta, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (pid, title, "", script, script,
         json.dumps([title], ensure_ascii=False), "[]",
         "老板口播", "智能", "中文", voice_id, avatar_id, "",
         json.dumps({"mobile": True, "item_id": item_row["id"],
                     "tier_code": tier_code}, ensure_ascii=False),
         now, now))
    ov = identity.owner_value()
    if ov is not None:
        conn.execute("UPDATE projects SET owner_user_id=? WHERE id=?", (ov, pid))
    return pid


def _spawn_generate(iid: str, pid: str, owner: str, tok: str,
                    charge_ref, tier_code: str = "ordinary") -> None:
    """后台单 worker 串行跑流水线；建链前抛错则退扣 + 标失败。"""
    def _work():
        identity.bind(owner, tok)
        with _worker_lock:
            try:
                s = _make_scheduler(_conn())
                # 文案/标题已就绪，从 tts 起跑（跳过 asr/rewrite/title，省 3 次云调用）
                s.run_project(pid, mode="normal", from_stage="tts",
                              charge_ref=charge_ref, tier_code=tier_code)
            except Exception as e:
                if charge_ref:
                    try:
                        sale_tiers.refund(_conn(), charge_ref)
                    except Exception:
                        pass
                try:
                    c = _conn()
                    c.execute(
                        "UPDATE mobile_items SET status='failed', error=?, "
                        "updated_at=? WHERE id=?",
                        (str(e)[:300], _now(), iid))
                    c.commit()
                except Exception:
                    pass
                make_emitter()({"type": "RunError", "message": str(e),
                                "item_id": iid, "owner_user_id": owner})
    threading.Thread(target=_work, daemon=True).start()


@router.post("/items/{iid}/generate")
def generate_item(iid: str, body: Optional[GenerateIn] = None):
    conn = _conn()
    row = _assert_item(conn, iid)
    cur = _item_status(conn, row)["status"]
    if cur == "generating":
        raise HTTPException(409, "正在生成中，请稍候")
    if cur == "done":
        raise HTTPException(409, "该条目已生成完成")
    selection = _media_selection(body)
    tier_code = body.tier_code if body else "ordinary"
    sale_tiers.require_generatable(conn, tier_code)
    owner, tok = identity.uid(), identity.token()
    # 按成片时长计费：先按这条文案估秒数扣积分，成片后按实测多退少补。
    charge_ref = sale_tiers.reserve(conn, owner, tier_code,
                                    sale_tiers.estimate_seconds(row["script"]))
    if not charge_ref:
        tier = sale_tiers.get_tier(conn, tier_code)
        need = sale_tiers.cost_of(sale_tiers.points_per_minute(tier),
                                  sale_tiers.estimate_seconds(row["script"]))
        raise HTTPException(
            400, f"积分不足，请先充值：本条预计 {need} 积分，"
                 f"当前余额 {points.balance(conn, owner)} 积分")
    try:
        pid = _create_project_for_item(conn, row, tier_code=tier_code, **selection)
        conn.execute(
            "UPDATE mobile_items SET project_id=?, voice_id=?, avatar_id=?, tier_code=?, "
            "status='generating', video_path=NULL, error=NULL, updated_at=? WHERE id=?",
            (pid, selection["voice_id"], selection["avatar_id"], tier_code, _now(), iid))
        conn.commit()
    except Exception:
        if charge_ref:
            sale_tiers.refund(conn, charge_ref)
        raise
    _spawn_generate(iid, pid, owner, tok, charge_ref, tier_code)
    return {"ok": True, "item_id": iid, "project_id": pid, "tier_code": tier_code,
            "status": "generating", **selection}


@router.post("/batches/{bid}/generate-batch")
def generate_batch(bid: str, body: Optional[GenerateIn] = None):
    conn = _conn()
    _assert_batch(conn, bid)
    selection = _media_selection(body)
    tier_code = body.tier_code if body else "ordinary"
    sale_tiers.require_generatable(conn, tier_code)
    rows = conn.execute(
        "SELECT * FROM mobile_items WHERE batch_id=? " + identity.pred_and() +
        " ORDER BY created_at ASC", (bid,) + identity.args()).fetchall()
    owner, tok = identity.uid(), identity.token()
    started, skipped = 0, 0
    for row in rows:
        if _item_status(conn, row)["status"] != "pending":
            skipped += 1
            continue
        charge_ref = sale_tiers.reserve(conn, owner, tier_code,
                                        sale_tiers.estimate_seconds(row["script"]))
        if not charge_ref:
            break  # 当前档位余额耗尽即停
        try:
            pid = _create_project_for_item(conn, row, tier_code=tier_code, **selection)
            conn.execute(
                "UPDATE mobile_items SET project_id=?, voice_id=?, avatar_id=?, tier_code=?, "
                "status='generating', video_path=NULL, error=NULL, updated_at=? WHERE id=?",
                (pid, selection["voice_id"], selection["avatar_id"], tier_code,
                 _now(), row["id"]))
            conn.commit()
        except Exception:
            if charge_ref:
                sale_tiers.refund(conn, charge_ref)
            raise
        _spawn_generate(row["id"], pid, owner, tok, charge_ref, tier_code)
        started += 1
    bal = points.balance(conn, owner)
    return {"ok": True, "batch_id": bid, "started": started, "tier_code": tier_code,
            "skipped": skipped, "balance": bal, **selection}


@router.get("/items/{iid}/video")
def item_video(iid: str):
    conn = _conn()
    row = _assert_item(conn, iid)
    if not row["project_id"]:
        raise HTTPException(404, "视频尚未生成")
    st = _item_status(conn, row)
    if st["status"] != "done":
        raise HTTPException(404, "视频尚未生成完成")
    mp = _resolve_video(conn, row["project_id"])
    if not mp:
        raise HTTPException(404, "成片文件不存在")
    root = identity.artifacts_dir().resolve()
    p = Path(mp).resolve()
    # 安全：只允许播放当前用户 artifacts 分片内的文件
    if root not in p.parents or not p.is_file():
        raise HTTPException(404, "成片文件不存在")
    return FileResponse(p)


@router.delete("/items/{iid}")
def delete_item(iid: str):
    conn = _conn()
    row = _assert_item(conn, iid)
    if _item_status(conn, row)["status"] == "generating":
        raise HTTPException(409, "生成中，暂无法删除")
    conn.execute("DELETE FROM mobile_items WHERE id=? " + identity.pred_and(),
                 (iid,) + identity.args())
    conn.commit()
    return {"ok": True}
