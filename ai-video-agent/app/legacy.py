"""第二套 UI · 4.0 经典皮肤挂载层（底座收敛）。

把 AIAgent-clone 的单文件 FastAPI 作为子应用挂到 /classic，
与工程版共用同一进程、同一端口（收敛后 :8765）：

    GET /classic/        -> 经典皮肤 static/index.html
    /classic/api/*       -> 经典 4.0 全套业务接口（51 条路由）
    /classic/file        -> 经典素材文件服务

之所以用文件直载而不是 import，是因为两套项目都把包命名为 app，
直接 sys.path 引入会互相遮蔽；spec_from_file_location 可隔离。

经典引擎加载失败时降级为诊断页，不拖垮主底座启动。
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

# ai-video-agent/app/legacy.py -> parents[2] == 5.8 工作目录（源码态）
#                                  或 发行包根（server/app/legacy.py -> parents[2] == 包根）
_WORKSPACE = Path(__file__).resolve().parents[2]
LEGACY_PREFIX = "/classic"


def _resolve_legacy_dir() -> Path:
    """解析经典引擎目录：环境变量优先，否则按常见布局自动探测。

    不依赖外部启动器设置 AIV_LEGACY_DIR 也能加载：
      - 源码开发态：<工作目录>/AIAgent-clone
      - 发行包态：  <包根>/classic
    任一候选含 app.py 即采用；都没有则回退默认路径，诊断页会如实报错。
    """
    env = os.environ.get("AIV_LEGACY_DIR")
    if env:
        return Path(env)
    for candidate in (_WORKSPACE / "AIAgent-clone", _WORKSPACE / "classic"):
        if (candidate / "app.py").exists():
            return candidate
    return _WORKSPACE / "AIAgent-clone"


LEGACY_DIR = _resolve_legacy_dir()


def load_legacy() -> tuple[FastAPI | None, str]:
    """返回 (子应用, 诊断信息)。"""
    entry = LEGACY_DIR / "app.py"
    if not entry.exists():
        return None, f"未找到经典引擎入口：{entry}"
    try:
        spec = importlib.util.spec_from_file_location("aiv_legacy_app", entry)
        if spec is None or spec.loader is None:
            return None, "无法构建 import spec"
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod.app, f"已加载 {entry.name}（{len(mod.app.routes)} 条路由）"
    except Exception as exc:  # 依赖缺失 / 兼容问题不拖垮主底座
        return None, f"{type(exc).__name__}: {exc}"


def _fallback(diagnosis: str) -> FastAPI:
    sub = FastAPI()

    @sub.get("/{path:path}")
    def _hint(path: str):
        return HTMLResponse(
            "<meta charset='utf-8'><h2>4.0 经典界面暂不可用</h2>"
            f"<p>{diagnosis}</p>"
            "<p>工程版仍在 <a href='/'>首页</a> 正常运行。</p>",
            status_code=503)

    return sub


def mount_legacy(app: FastAPI) -> str:
    """把经典皮肤挂到主底座，返回供 /api/health 暴露的诊断信息。"""
    sub, diagnosis = load_legacy()
    app.mount(LEGACY_PREFIX, sub if sub is not None else _fallback(diagnosis),
              name="classic-ui")
    return diagnosis
