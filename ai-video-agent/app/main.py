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
from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, identity
from .legacy import mount_legacy
from .services.events import bus
from .routers import (assets, auth, douyin_text, inspirations, jobs,
                       license_api, license_v2_api, m40_contract, m40_full, m40_title, media, metrics, models,
                       projects, recycle)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    conn = db.init()
    applied = db.migrate(conn)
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
app.include_router(assets.router, dependencies=_GUARD)
app.include_router(models.router, dependencies=_GUARD)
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
            "ui": {"engineering": "/", "classic": "/classic/",
                   "themes": 6, "base": "single-process"},
            "legacy_ui": LEGACY_STATUS}


@app.get("/api/health/engines")
def health_engines():
    """兼容引擎增强链路自检：客户一眼可见「这次到底用没用上 4.0」。"""
    from adapters.local import m40
    return m40.self_check()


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
    # 静态直链鉴权：Cookie / ?token= / Bearer 任一有效即可；单机态直接放行。
    if not identity.is_multi():
        return ""
    tok = auth.token_from_request(request)
    u = auth.user_id_for_token(tok)
    if not u:
        raise HTTPException(403, "未登录或会话已过期")
    identity.bind(u, tok)
    return u


def _serve(root: Path, path: str):
    p = (root / path).resolve()
    if root.resolve() not in p.parents or not p.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(p)


@app.get("/media-uploads/{path:path}")
def media_uploads(path: str, request: Request):
    u = _static_uid(request)
    return _serve(identity.uploads_dir(u), path)


@app.get("/media/{path:path}")
def media_builtin(path: str, request: Request):
    # 4.0 随包内置素材：只读共享，多用户下仍需登录，不分片。
    _static_uid(request)
    return _serve(_media_dir, path)


# artifacts/{project_id}/{stage}/ 下的 srt/wav 等，供五步向导试听与下载
@app.get("/artifacts/{path:path}")
def artifacts(path: str, request: Request):
    u = _static_uid(request)
    return _serve(identity.artifacts_dir(u), path)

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
            return FileResponse(idx)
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
