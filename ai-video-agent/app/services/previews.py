"""预览版转码与一次性下载授权。

owner 拍板的最优解：
- 未付费只能播 720p 带水印的 preview.mp4，成片 final.mp4 直链直接 403；
- 付费后由 /api/projects/{id}/download-link 签发一次性短链（默认 5 分钟）。
"""
from __future__ import annotations

import shutil
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import HTTPException

GRANT_TTL_SECONDS = 300
KINDS = ("video", "cover", "audio", "srt")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    root = Path(__file__).resolve().parents[2]
    for name in ("ffmpeg.exe", "ffmpeg"):
        for base in (root / "bin", root / "vendor" / "ffmpeg" / "bin"):
            cand = base / name
            if cand.is_file():
                return str(cand)
    return ""


def _watermark() -> str:
    """能拿到系统字体就压一行「预览」，拿不到只做降分辨率（不影响主流程）。"""
    for font in (Path("C:/Windows/Fonts/msyh.ttc"), Path("C:/Windows/Fonts/simhei.ttf")):
        if font.is_file():
            path = str(font).replace("\\", "/").replace(":", "\\:")
            return (f",drawtext=fontfile='{path}':text='预览版':fontcolor=white@0.55:"
                    "fontsize=36:x=w-tw-32:y=h-th-32")
    return ""


def make_preview(src: Path, dst: Path) -> bool:
    """720p / 低码率 / 带「预览版」水印；失败返回 False（不阻断出片）。"""
    ff = _ffmpeg()
    if not ff or not src.is_file():
        return False
    vf = "scale=1280:-2" + _watermark()
    cmd = [ff, "-y", "-loglevel", "error", "-i", str(src),
           "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
           "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(dst)]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and dst.is_file() and dst.stat().st_size > 0


def create_grant(conn, uid: str, project_id: str, kind: str) -> dict:
    if kind not in KINDS:
        raise HTTPException(400, "不支持的文件类型")
    gid = uuid.uuid4().hex
    now = _now()
    exp = now + timedelta(seconds=GRANT_TTL_SECONDS)
    conn.execute(
        "INSERT INTO download_grants(id, uid, project_id, kind, created_at, expires_at) "
        "VALUES (?,?,?,?,?,?)",
        (gid, uid, project_id, kind, now.isoformat(timespec="seconds"),
         exp.isoformat(timespec="seconds")))
    conn.commit()
    return {"id": gid, "kind": kind, "url": f"/api/dl/{gid}",
            "expires_at": exp.isoformat(timespec="seconds"),
            "ttl_seconds": GRANT_TTL_SECONDS}


def backfill(conn, limit: int = 50) -> dict:
    """给历史项目补转码预览版：只处理有 video_url 但缺 preview_url 的记录。

    返回值区分三种结局：
    - built：新转出 preview.mp4 并写回 preview_url；
    - missing：库里记着 video_url，但磁盘产物已被清理（历史数据），
      无法补转码，只统计不写库，前端照常把成片 URL 降级为空；
    - failed：源文件在，但 ffmpeg 转码失败。
    """
    from .. import identity

    rows = conn.execute(
        "SELECT id, owner_user_id, video_url FROM projects "
        "WHERE (preview_url IS NULL OR preview_url='') AND video_url LIKE '/artifacts/%' "
        "ORDER BY created_at DESC LIMIT ?", (max(1, min(int(limit), 200)),)).fetchall()
    built = missing = failed = 0
    for r in rows:
        root = identity.artifacts_dir(r["owner_user_id"] or None)
        rel = r["video_url"][len("/artifacts/"):]
        src = root / rel
        if not src.is_file():
            missing += 1
            continue
        dst = src.with_name("preview.mp4")
        if not dst.is_file() and not make_preview(src, dst):
            failed += 1
            continue
        conn.execute("UPDATE projects SET preview_url=? WHERE id=?",
                     ("/artifacts/" + dst.relative_to(root).as_posix(), r["id"]))
        conn.commit()
        built += 1
    return {"scanned": len(rows), "built": built, "missing": missing,
            "failed": failed}


def consume_grant(conn, gid: str) -> dict:
    row = conn.execute("SELECT * FROM download_grants WHERE id=?", (gid,)).fetchone()
    if not row:
        raise HTTPException(404, "下载链接无效")
    if row["used_at"]:
        raise HTTPException(410, "下载链接已使用，请重新获取")
    if datetime.fromisoformat(row["expires_at"]) < _now():
        raise HTTPException(410, "下载链接已过期，请重新获取")
    conn.execute("UPDATE download_grants SET used_at=? WHERE id=?",
                 (_now().isoformat(timespec="seconds"), gid))
    conn.commit()
    return dict(row)
