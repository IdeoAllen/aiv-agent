"""全局配置：路径与端口。纯标准库。

一期 :8765 仅监听 127.0.0.1（局域网/伴侣端属二期）。
线性流水线版：删画布路径，新增 artifacts/uploads 目录（ADR-0002）。
"""
import os
import shutil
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
BACKUP_DIR = DATA_DIR / "backups"            # 每日数据库快照（保留 7 份）
EXAMPLES_DIR = DATA_DIR / "examples"
SAMPLE_ASSETS_DIR = EXAMPLES_DIR / "sample_assets"
ARTIFACTS_DIR = DATA_DIR / "artifacts"      # 每 stage 产物：artifacts/{project_id}/{stage}/
UPLOADS_DIR = DATA_DIR / "uploads"          # 用户上传：声音样本/形象照片/素材

CAPABILITY_PATH = CONTRACTS_DIR / "capability.json"
# ADR-0072: two model config editions; empty by default = zero regression.
MODEL_EDITION = os.environ.get("AIV_MODEL_EDITION", "").strip().lower()

# 部署形态：local = 本地终身版（默认，行为零回归）；saas = 官方托管 Web 版。
# saas 下：强制多用户与积分扣费、本机授权门放行、普通档也走云唇形。
DEPLOY_MODE = os.environ.get("AIV_DEPLOY_MODE", "local").strip().lower()


def is_saas() -> bool:
    return DEPLOY_MODE in ("saas", "web", "cloud")

# 单机版授权门禁：未激活只停在授权页，激活后才能调业务接口。
# 未显式指定时按「是否在发行包里」自动判定：包内 server 的同级有 runtime/，
# 就该要求激活；源码树（开发 / 自动化测试）不拦，行为零回归。
_forced_license = os.environ.get("AIV_LICENSE_ENFORCED", "").strip()
LICENSE_ENFORCED = ((_forced_license == "1") if _forced_license in ("0", "1")
                    else (ROOT.parent / "runtime").exists())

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
              ARTIFACTS_DIR, UPLOADS_DIR, WEB_DIST_DIR, BACKUP_DIR):
        d.mkdir(parents=True, exist_ok=True)
    _seed_sample_assets()


def _seed_sample_assets() -> None:
    """自定义数据目录（AIV_DATA_DIR）首次启动时，把随包示意素材补进去。

    否则「本地示意」产物指向不存在的 data/examples 文件，任务记录里只剩绝对路径，
    前端音频/视频都无法加载。只复制缺失文件，不覆盖用户已放的同名素材。
    """
    if not SAMPLE_ASSETS_DIR.exists():
        return
    bundled = Path(__file__).resolve().parents[1] / "data" / "examples" / "sample_assets"
    if not bundled.is_dir() or bundled.resolve() == SAMPLE_ASSETS_DIR.resolve():
        return
    for src in bundled.iterdir():
        if not src.is_file():
            continue
        dst = SAMPLE_ASSETS_DIR / src.name
        if not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass
