"""AI 短视频智能体 · 统一底座（FastAPI :8765）。

启动：python -m uvicorn app.main:app --host 127.0.0.1 --port 8765

底座收敛（2026-11-26）：单进程 / 单端口 / 双 UI / 6 主题
    /              -> 工程版「一念」SPA（6 主题）
    /classic/      -> 4.0 经典皮肤（含全套经典业务 API，见 app/legacy.py）
    /api/*         -> 工程版接口
    /classic/api/* -> 经典接口（由子应用承载，不与工程版冲突）

一期 :8765 仅监听 127.0.0.1（局域网/伴侣端属二期）。
线性流水线版（ADR-0002）：复刻 4.0 功能，回归 1.0 架构。
"""
from __future__ import annotations

import asyncio
import mimetypes
from contextlib import asynccontextmanager
from typing import Optional

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, identity
from .legacy import mount_legacy
from .services.events import bus
from .routers import (audio_video_service, auth, credits_api, douyin_text, inspirations, jobs,
                       license_api, license_v2_api, m40_contract, m40_full, m40_title, media, metrics, models,
                       mobile_api, pay_notify, projects, recycle, tiers_api)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    # 迁移前先备份数据库：升级出问题还能回到昨天的快照（每日一份，保留 7 份）。
    from .services import safety
    print(f"[safety] {safety.daily_backup()}")
    conn = db.init()
    applied = db.migrate(conn)
    # 首次启动的销售演示数据：订单为空才写，已有真实数据的库不动（AIV_DEMO_SEED=0 可关）。
    try:
        from .services import demo_seed
        result = demo_seed.seed(conn)
        if result.get("seeded"):
            print(f"[demo] 已写入销售演示数据：{result}")
    except Exception as e:
        print(f"[demo] 演示数据写入失败（不影响启动）：{e}")
    # 余额 vs 流水对账：以流水为准修正，账面上不留对不上的数。
    try:
        print(f"[safety] {safety.wallet_audit(conn)}")
    except Exception as e:
        print(f"[safety] 对账失败（不影响启动）：{e}")
    conn.close()
    bus.bind_loop(asyncio.get_running_loop())
    app.state.migrations = applied
    # ADR-0117：服务器多用户态重启后恢复 queued 任务（单机态 no-op，零回归）。
    if identity.is_multi():
        try:
            jobs.resume_queued()
        except Exception as e:
            print(f"[ADR-0117] resume queued failed: {e}")
    # 4.0 回拉 URL 的端口单一数据源：注入本服务实际监听端口。
    # 若以 `uvicorn --port 18770` 启动却漏设 AIV_PORT，m40 会在首次生成
    # 回拉 URL 时探测并自愈（见 m40.resolve_self_port），不再静默降级。
    try:
        from adapters.local import m40 as _m40
        _m40.set_self_port(config.PORT)
    except Exception:
        pass
    # 后台预热机器码 CIM 查询（约 3s）：让首个 /api/license/status 不再阻塞前端首屏
    import threading
    from license import machine_id as _machine_id
    threading.Thread(target=_machine_id.machine_fingerprint,
                     name="machine-fp-warmup", daemon=True).start()
    yield


app = FastAPI(title="AI 短视频智能体 · 线性流水线版",
              version="1.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173",
                   "http://127.0.0.1:8765", "http://localhost:8765"],
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)

# 单机版授权门禁（2026-12-18）：发行版启动器置 AIV_LICENSE_ENFORCED=1，
# 未激活时除授权/登录/健康检查外的业务接口一律 403，前端据此停在授权页。
# 源码开发与自动化测试默认不置位，行为零回归。
_LICENSE_FREE = ("/api/license", "/api/auth", "/api/health", "/api/pay")


@app.middleware("http")
async def license_gate(request: Request, call_next):
    if config.LICENSE_ENFORCED and not config.is_saas():
        path = request.url.path
        blocked = path.startswith("/api/") or path.startswith("/ws/")
        if blocked and not path.startswith(_LICENSE_FREE):
            if not license_api.activated():
                return JSONResponse(
                    {"detail": "软件尚未激活，请先输入授权码后再使用"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def _identity_mw(request: Request, call_next):
    # ADR-0117：在 ASGI 请求上下文里绑定身份，使同步路由（run_in_threadpool）
    # 也能继承 uid；每个请求先重置，杜绝线程池复用导致的身份串号。
    # 401 校验仍由各业务 router 的 require_user 依赖负责（白名单不挂）。
    identity.bind(identity.LOCAL_UID)
    if identity.is_multi():
        tok = auth.token_from_request(request)
        u = auth.user_id_for_token(tok)
        if u:
            identity.bind(u, tok)
    return await call_next(request)


# ADR-0117：资源类 router 统一挂归属依赖。单机零配置态 require_user 直接放行；
# 服务器多用户态无有效 token 一律 401。白名单（不挂）：auth 登录注册、license 授权探测、
# 4.0 技术契约（douyin_text / m40_*，本机引擎回调，无跨用户资源）、classic 子应用。
_GUARD = [Depends(auth.require_user)]
app.include_router(auth.router)
app.include_router(projects.router, dependencies=_GUARD)
app.include_router(jobs.router, dependencies=_GUARD)
app.include_router(models.router, dependencies=_GUARD)
# ADR-0124 扩展 · 按条售卖：额度查询 + 兑换码核销（登录态，多用户隔离）
app.include_router(credits_api.router, dependencies=_GUARD)
# 三档选购 + 管理员定价/套餐配置；管理员路由独立二次鉴权。
app.include_router(tiers_api.router, dependencies=_GUARD)
app.include_router(tiers_api.admin_router)
# 站内积分：余额与流水（登录态，按 uid 隔离）
app.include_router(tiers_api.points_router, dependencies=_GUARD)
app.include_router(pay_notify.router)  # 微信回调由签名校验，不能挂登录守卫
# 移动端成片库（需求 #5）：登录态 + 按 uid 隔离，与桌面 5 步向导解耦
app.include_router(mobile_api.router, dependencies=_GUARD)
app.include_router(license_api.router)
app.include_router(license_v2_api.router)  # ADR-0119 并存（界面零改，无 _GUARD 与旧激活门一致）
app.include_router(media.router, dependencies=_GUARD)
app.include_router(metrics.router, dependencies=_GUARD)
app.include_router(inspirations.router, dependencies=_GUARD)
# 4.0 原路径文案提取接口（ADR-0032 技术复刻）：/text/douyin/*，非 /api 前缀，
# 与经典皮肤 /classic/api/* 互不冲突；注册必须在 SPA catch-all 之前。
app.include_router(douyin_text.router)
# 4.0 原路径契约（ADR-0033）：/config/*、/algorithm/status/、进度/模板/平台等。
# 与 /text/* 同属 4.0 底层技术契约，注册必须在 SPA catch-all 之前。
app.include_router(m40_contract.router)
# 独立音频 / 视频服务门面（ADR-0137 选项 A）：/audio/generate/、/video/meta_human_video/。
# 与 m40 契约同属 4.0 底层技术契约，注册必须在 SPA catch-all 之前。
app.include_router(audio_video_service.router)
# 4.0 标题话题 skill 原路径（ADR-0037）：/title/、/title/v2/。
# 与 /text/*、/config/* 同属 4.0 底层技术契约，注册必须在 SPA catch-all 之前。
app.include_router(m40_title.router)
# 4.0 全量 skill 契约补齐（ADR-0039）：/chat/aliyun/ 等 15 个原路径，
# 能真实接线的接自有真值，引擎专属如实回显不造假。注册必须在 SPA catch-all 之前。
app.include_router(m40_full.router)
# 双闭环 P2：末端发布结果 / 效果指标 / 对标（ADR-0038，界面零新增）
from app.routers import publish_metrics as publish_metrics_router
app.include_router(publish_metrics_router.router, dependencies=_GUARD)
# 双闭环 P3：对标榜首 → 再拆解 → 下一轮生产起点（ADR-0040，界面零新增）。
# 独立前缀 /api/recycle，写路由仅 POST /run 且必填 source_project_id。
app.include_router(recycle.router, dependencies=_GUARD)

# ---- 第二套 UI：4.0 经典皮肤（底座收敛：单进程 / 单端口）----
# 必须注册在下方 /{full_path:path} 兜底之前，否则会被 SPA 路由吞掉。
LEGACY_STATUS = mount_legacy(app)


_UI_ENTRY = {"path": "", "mtime": 0.0}


def ui_entry() -> str:
    """当前磁盘上前端的入口脚本名（assets/index-xxxx.js）。

    前端启动时拿它跟自己加载的脚本比对：不一致说明程序更新过但窗口还是旧的，
    直接强制刷新，避免「程序还在跑、界面还是老版」。
    """
    idx = config.WEB_DIST_DIR / "index.html"
    try:
        st = idx.stat()
        if st.st_mtime != _UI_ENTRY["mtime"]:
            html = idx.read_text(encoding="utf-8", errors="ignore")
            entry = ""
            for part in html.split('src="')[1:]:
                cand = part.split('"')[0]
                if "assets/index-" in cand:
                    entry = cand
                    break
            _UI_ENTRY.update(path=entry, mtime=st.st_mtime)
        return _UI_ENTRY["path"]
    except OSError:
        return ""


@app.get("/api/health")
def health():
    # 注意：本端点被 m40.resolve_self_port() 用作端口探测目标，
    # 因此此处不得调用 m40.self_base()/self_check()，否则递归探测自身。
    return {"ok": True, "service": "ai-video-agent",
            "port": config.PORT,
            "schema_version": config.SCHEMA_VERSION,
            "migrations": getattr(app.state, "migrations", []),
            "stages": list(config.STAGES),
            "mode": "windows-phase1-linear",
            "ui": {"engineering": "/", "themes": 2, "base": "single-process"},
            "ui_entry": ui_entry(),
            "legacy_ui": LEGACY_STATUS}


@app.get("/api/health/engines")
def health_engines():
    """兼容引擎增强链路自检：客户一眼可见「这次到底用没用上 4.0」。"""
    from adapters.local import m40
    return m40.self_check()


@app.get("/api/health/core-modules")
def health_core_modules():
    """核心模块（音色 / 唇形 / 编排）现状只读快照。

    仅读 ``core_modules.module_status()``，不触发任何引擎调用、不新增写接口；
    阻塞项 / 降级状态如实返回，不伪造 degraded=false。
    """
    from adapters.local import core_modules
    return core_modules.module_status()


@app.websocket("/ws/progress")
async def ws_progress(ws: WebSocket):
    u = ""
    if identity.is_multi():
        # 同域 Cookie 自动携带；?token= 兼容深链直登（无 Cookie 场景）。
        tok = auth.token_from_request(ws)
        u = auth.user_id_for_token(tok) or ""
        if not u:
            await ws.close(code=4403)
            return
    await ws.accept()
    q = bus.subscribe(u)
    try:
        while True:
            event = await q.get()
            await ws.send_json(event)
    except WebSocketDisconnect:
        pass
    finally:
        bus.unsubscribe(q)


# ---- 静态托管（ADR-0005 / ADR-0117）----
# 单机零配置态：路径 == 原全局常量，FileResponse 与 StaticFiles 等价（Range/206 完整）。
# 服务器多用户态：强制票据 + 按 uid 分片目录，杜绝裸直链越权。
# /media-uploads 必须先于 /media 注册，避免前缀歧义。
_media_dir = identity.static_media_dir()
_media_dir.mkdir(parents=True, exist_ok=True)
identity.uploads_dir().mkdir(parents=True, exist_ok=True)
identity.artifacts_dir().mkdir(parents=True, exist_ok=True)


def _static_uid(request: Request) -> str:
    # 静态直链鉴权：Cookie / ?token= / Bearer 任一有效即可。
    tok = auth.token_from_request(request)
    u = auth.user_id_for_token(tok)
    if u:
        identity.bind(u, tok)
        return u
    # 单机版：只说 127.0.0.1，本来就是一台机器一个用户，<audio>/<video> 直链
    # 带不了 Authorization 头，必须放行，否则「试听/预览点了没反应」。
    # 服务器多用户态（AIV_MULTI_USER=1）仍然一律要求登录，避免把片子链接外发。
    if not identity.is_multi():
        return ""
    raise HTTPException(403, "未登录或会话已过期")


def _iter_range(p: Path, start: int, length: int, chunk: int = 256 * 1024):
    with open(p, "rb") as fh:
        fh.seek(start)
        left = length
        while left > 0:
            data = fh.read(min(chunk, left))
            if not data:
                break
            left -= len(data)
            yield data


def _serve(root: Path, path: str, request: Optional[Request] = None):
    """鉴权后的流式输出：支持 Range（206 分段），视频可拖动且不整文件进内存。"""
    p = (root / path).resolve()
    if root.resolve() not in p.parents or not p.is_file():
        raise HTTPException(404, "文件不存在或已被清理，请重新生成后再试")
    size = p.stat().st_size
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    headers = {"Accept-Ranges": "bytes",
               "Cache-Control": "private, max-age=0, no-store"}
    rng = (request.headers.get("range") if request else "") or ""
    if rng.startswith("bytes=") and size > 0:
        spec = rng[6:].split(",")[0].strip()
        try:
            if spec.startswith("-"):
                start = max(0, size - int(spec[1:]))
                end = size - 1
            else:
                a, _, b = spec.partition("-")
                start = int(a or 0)
                end = int(b) if b else size - 1
        except ValueError:
            start, end = 0, size - 1
        start = max(0, min(start, size - 1))
        end = max(start, min(end, size - 1))
        length = end - start + 1
        headers.update({
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Length": str(length),
            "Content-Disposition": "inline",
        })
        return StreamingResponse(_iter_range(p, start, length), status_code=206,
                                 media_type=mime, headers=headers)
    headers["Content-Length"] = str(size)
    return StreamingResponse(_iter_range(p, 0, size), media_type=mime, headers=headers)


@app.get("/media-uploads/{path:path}")
def media_uploads(path: str, request: Request):
    u = _static_uid(request)
    return _serve(identity.uploads_dir(u), path, request)


# 高品质档 OmniHuman 要求音频为公网可访问 URL：该目录只放转码后的临时配音，
# 文件名随机 UUID，供云端拉取；不含用户私有素材，故不做登录校验。
_public_media_dir = config.DATA_DIR / "media-public"
_public_media_dir.mkdir(parents=True, exist_ok=True)


@app.get("/media-public/{path:path}")
def media_public(path: str, request: Request):
    return _serve(_public_media_dir, path, request)


@app.get("/media-avatars/{path:path}")
def media_avatars(path: str, request: Request):
    # 账号头像是公开展示物（头像本身无需保密），按文件名直读，img 标签零配置可用。
    return _serve(config.DATA_DIR / "avatars", path, request)


@app.get("/media/{path:path}")
def media_builtin(path: str, request: Request):
    # 4.0 随包内置素材：只读共享，多用户下仍需登录，不分片。
    _static_uid(request)
    return _serve(_media_dir, path, request)


def _is_final_video(path: str) -> bool:
    """成片判定：editor 阶段产出的 mp4（含示例模式 demo.mp4），排除预览版。"""
    low = path.lower()
    return low.endswith(".mp4") and "/editor/" in f"/{low}" and not low.endswith("preview.mp4")


# artifacts/{project_id}/{stage}/ 下的 srt/wav 等，供五步向导试听与下载
@app.get("/artifacts/{path:path}")
def artifacts(path: str, request: Request):
    u = _static_uid(request)
    root = identity.artifacts_dir(u)
    # 未付费不得拿成片：editor 成片直链直接 402，只允许 preview.mp4 预览
    if _is_final_video(path):
        _deny_unpaid_final(path)
    return _serve(root, path, request)


def _deny_unpaid_final(path: str) -> None:
    from .services import unpaid

    pid = path.split("/", 1)[0]
    conn = db.init()
    row = conn.execute("SELECT owner_user_id FROM projects WHERE id=?", (pid,)).fetchone()
    if not row:
        return
    owner = (row["owner_user_id"] or "") or identity.uid()
    if unpaid.pending_for_project(conn, owner, pid):
        raise HTTPException(402, "该成片尚未支付，当前仅提供预览版")


@app.get("/api/dl/{gid}")
def download_by_grant(gid: str):
    """一次性签名短链：付费后签发，5 分钟有效、用一次即废。"""
    from .services import previews

    conn = db.init()
    row = previews.consume_grant(conn, gid)
    proj = conn.execute("SELECT * FROM projects WHERE id=?",
                        (row["project_id"],)).fetchone()
    if not proj:
        raise HTTPException(404, "项目不存在")
    col = {"video": "video_url", "cover": "cover_url",
           "audio": "audio_url", "srt": "srt_url"}[row["kind"]]
    url = proj[col] or ""
    if not url.startswith("/artifacts/"):
        raise HTTPException(404, "产物尚未生成")
    path = identity.artifacts_dir(row["uid"]) / url[len("/artifacts/"):]
    if not path.is_file():
        raise HTTPException(404, "产物文件已被清理，请重新生成")
    name = {"video": "成片.mp4", "cover": "封面.png",
            "audio": "口播音频.wav", "srt": "字幕.srt"}[row["kind"]]
    return FileResponse(str(path), filename=name,
                        headers={"Cache-Control": "no-store"})

# ---- 静态托管（vite build 产物）----
if config.WEB_DIST_DIR.exists() and any(config.WEB_DIST_DIR.iterdir()):
    app.mount("/assets", StaticFiles(directory=config.WEB_DIST_DIR / "assets"),
              name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        # 未知 /api/* 且未被上方任何真实路由命中时，显式返回 404 JSON。
        # 否则前端拼错接口会拿到 index.html（200 text/html），res.json() 直接报错、
        # 排查困难。注意：/classic/api/* 由独立子应用承载，不经过这里；
        # 非 /api 前缀一律按 SPA history 路由处理（前端路由 + 静态资源）。
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse(
                status_code=404,
                content={"detail": "接口不存在",
                         "path": "/" + full_path,
                         "hint": "工程版接口以 /api/ 开头；前端页面请访问 / 而非 /api/"})
        # 静态文件优先（brand/ 等 vite public 资源），否则回落 SPA 入口。
        # 只挂载 /assets 会让 /brand/logo.svg 被当成路由返回 index.html（破图）。
        if full_path:
            root = config.WEB_DIST_DIR.resolve()
            candidate = (root / full_path).resolve()
            if root in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
        idx = config.WEB_DIST_DIR / "index.html"
        if idx.exists():
            # index.html 必须每次回源校验：重新构建后旧 HTML 仍指向已删除的
            # 哈希 chunk，懒加载路由会静默失败（表现为点菜单/按钮「没反应」）。
            return FileResponse(idx, headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            })
        return HTMLResponse("<h1>web_dist 未构建</h1>")
else:
    @app.get("/")
    def root():
        return HTMLResponse(
            "<h2>AI 短视频智能体 · 线性流水线版（一期后端已启动）</h2>"
            "<p>前端未构建：请运行 <code>npm run dev</code>（Vite :5173），"
            "或 <code>npm run build</code> 后由本服务静态托管。</p>"
            "<p>接口：<a href='/docs'>/docs</a> · "
            "<a href='/api/health'>/api/health</a></p>")


if __name__ == "__main__":
    import uvicorn
    config.ensure_dirs()
    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT,
                reload=False, log_level="info")
