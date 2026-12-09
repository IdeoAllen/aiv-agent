"""全局配置：路径与端口。纯标准库。

一期 :8765 仅监听 127.0.0.1（局域网/伴侣端属二期）。
线性流水线版：删画布路径，新增 artifacts/uploads 目录（ADR-0002）。
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # 项目根
APP_DIR = Path(__file__).resolve().parent              # app/
# 允许 AIV_DATA_DIR 覆盖（冒烟测试/多实例隔离用），默认项目 data/
DATA_DIR = Path(os.environ.get("AIV_DATA_DIR", str(ROOT / "data")))
MIGRATIONS_DIR = APP_DIR / "migrations"
CONTRACTS_DIR = ROOT / "adapters" / "contracts"
LICENSE_DIR = ROOT / "license"
WEB_DIST_DIR = ROOT / "app" / "web_dist"

DB_PATH = DATA_DIR / "app.db"
EXAMPLES_DIR = DATA_DIR / "examples"
SAMPLE_ASSETS_DIR = EXAMPLES_DIR / "sample_assets"
ARTIFACTS_DIR = DATA_DIR / "artifacts"      # 每 stage 产物：artifacts/{project_id}/{stage}/
UPLOADS_DIR = DATA_DIR / "uploads"          # 用户上传：声音样本/形象照片/素材

CAPABILITY_PATH = CONTRACTS_DIR / "capability.json"
# ADR-0072: two model config editions; empty by default = zero regression.
MODEL_EDITION = os.environ.get("AIV_MODEL_EDITION", "").strip().lower()

HOST = "127.0.0.1"
# 默认 8765；若被本机其它服务占用，可用 AIV_PORT 覆盖（不改源码）
PORT = int(os.environ.get("AIV_PORT", "8765"))
SCHEMA_VERSION = "1.0"

# 离线示例回放的节奏（毫秒），让六态进度肉眼可见
EXAMPLE_STEP_MS = 260

# 线性流水线（与 adapters.contracts.model.STAGES 一致；此处给路由层用，避免循环 import）
STAGES = ("asr", "rewrite", "title", "tts", "avatar", "editor", "cover", "publisher")


def ensure_dirs() -> None:
    for d in (DATA_DIR, EXAMPLES_DIR, SAMPLE_ASSETS_DIR,
              ARTIFACTS_DIR, UPLOADS_DIR, WEB_DIST_DIR):
        d.mkdir(parents=True, exist_ok=True)
