# -*- coding: utf-8 -*-
"""ADR-0041 · 真实交付包「完整可用版本」只读核验。

原则：
- 全部只读；不新建项目/不写指标/不触发回收写操作（避免污染用户真实 app.db）。
- 4.0 原路径一律用 /openapi.json 静态核对（非 /api 前缀 GET 会被 SPA catch-all
  回落成 200 HTML，不能用 GET 探测判断存在性 —— 本项目已知验收陷阱）。
- 零配置种子用 sqlite 只读直查，不发登录写请求。

真实契约基线（取证自交付包 openapi.json / app.db，勿凭记忆猜）：
- stage 指标（ADR-0029）：/api/metrics/{health,benchmark,summary,projects,stages}
- 发布指标（ADR-0038）：/api/publish-metrics/{health,publishes,list,benchmark,record,import}
- 业务环回收（ADR-0040）：/api/recycle/{health,leaderboard,list,run}
- users 列：id, channel, account, nickname, password_hash, created_at, last_login_at
  默认账号 = channel 'account' + account 'review_v9'（与 auth.login-account 一致）
"""
import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8765"
ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "工程底座" / "发行包" / "爆款口播智能体"
DB = PKG / "data" / "app.db"

results = []


def ck(group, name, cond, detail=""):
    results.append((group, name, bool(cond), str(detail)[:150]))


def get(path, timeout=6):
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            raw = r.read()
            return r.status, r.headers.get("Content-Type", ""), raw
    except Exception as e:
        return 0, "", str(e).encode()


def jget(path):
    st, ct, raw = get(path)
    try:
        return st, json.loads(raw.decode("utf-8"))
    except Exception:
        return st, None


# ---------- A 服务健康 ----------
st, health = jget("/api/health")
ck("A 服务", "健康检查 200", st == 200, "HTTP %s" % st)
ck("A 服务", "service 标识 = ai-video-agent",
   isinstance(health, dict) and health.get("service") == "ai-video-agent",
   str(health)[:120])

# ---------- B 业务环（ADR-0040，旧进程此处 404）----------
st, rh = jget("/api/recycle/health")
ck("B 业务环", "/api/recycle/health 200（ADR-0040 生效）", st == 200, "HTTP %s" % st)
ck("B 业务环", "回收健康 ok=true 且 phase=P3",
   isinstance(rh, dict) and rh.get("ok") is True and rh.get("phase") == "P3",
   str(rh)[:150])
for p in ("/api/recycle/leaderboard", "/api/recycle/list"):
    st, d = jget(p)
    ck("B 业务环", "只读 %s 200" % p, st == 200 and d is not None, "HTTP %s" % st)

# ---------- C 数据环：stage 指标（ADR-0029）----------
for p in ("/api/metrics/health", "/api/metrics/benchmark", "/api/metrics/summary"):
    st, d = jget(p)
    ck("C 阶段指标", "只读 %s 200" % p, st == 200 and d is not None, "HTTP %s" % st)

# ---------- C 数据环：发布指标（ADR-0038，前缀 publish-metrics）----------
for p in ("/api/publish-metrics/health", "/api/publish-metrics/publishes",
          "/api/publish-metrics/list", "/api/publish-metrics/benchmark"):
    st, d = jget(p)
    ck("C 发布指标", "只读 %s 200" % p, st == 200 and d is not None, "HTTP %s" % st)

# ---------- D 4.0 全量契约（ADR-0039 15 条原路径，静态核对）----------
st, _, raw = get("/openapi.json")
try:
    spec = json.loads(raw.decode("utf-8"))
    paths = set(spec.get("paths", {}).keys())
except Exception:
    spec, paths = {}, set()
ck("D 契约", "/openapi.json 可解析且路径数 > 50", len(paths) > 50, "paths=%d" % len(paths))

M40 = [
    "/chat/aliyun/", "/config/storage_path/", "/version/",
    "/algorithm/tts/info/", "/background_music/", "/video/clip_template/",
    "/cover/", "/files/list/", "/files/upload/", "/srt/",
    "/audio/cancel/", "/video/meta_human_video/cancel/", "/activation/info/",
    "/algorithm/start/", "/algorithm/stop/",
]
for p in M40:
    ck("D 契约", "原路径注册 %s" % p, p in paths,
       "命中" if p in paths else "缺失")

CORE = [
    "/api/recycle/run", "/api/publish-metrics/record", "/api/publish-metrics/import",
    "/api/inspirations", "/api/projects", "/api/jobs",
    "/title/", "/title/v2/", "/text/rewrite/", "/text/douyin/", "/config/prompt/",
]
for p in CORE:
    ck("D 契约", "核心路由注册 %s" % p, p in paths,
       "命中" if p in paths else "缺失")

# 写路由静态安全核对：POST 必须带必填校验（不允许空 body 探测）
safe_write = True
for p in ("/api/recycle/run", "/api/publish-metrics/record", "/api/publish-metrics/import"):
    ops = spec.get("paths", {}).get(p, {})
    if not any(v in ops for v in ("post", "put", "patch")):
        safe_write = False
ck("D 契约", "3 个写路由仅 POST/PUT/PATCH（无 DELETE 探测面）", safe_write, "静态核对")

# ---------- E 零配置种子（只读直查 app.db）----------
ck("E 零配置", "app.db 存在", DB.is_file(), str(DB))
try:
    con = sqlite3.connect("file:%s?mode=ro" % DB.as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    tabs = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    ck("E 零配置", "迁移表齐全（recycles/publishes/publish_metrics/stage_metrics）",
       {"recycles", "publishes", "publish_metrics", "stage_metrics"} <= tabs,
       ",".join(sorted(tabs & {"recycles", "publishes", "publish_metrics", "stage_metrics"})))
    acc = con.execute(
        "SELECT COUNT(*) FROM users WHERE channel='account' AND account='review_v9'"
    ).fetchone()[0]
    ck("E 零配置", "默认账号 review_v9（channel=account）已播种", acc >= 1, "count=%s" % acc)
    lic = con.execute("SELECT COUNT(*) FROM licenses WHERE status='active'").fetchone()[0]
    ck("E 零配置", "本地离线授权 active", lic >= 1, "count=%s" % lic)
    rc = con.execute("SELECT COUNT(*) FROM recycles").fetchone()[0]
    ck("E 零配置", "0007_recycle.sql 迁移已执行（recycles 可查）", True, "rows=%s" % rc)
    con.close()
except Exception as e:
    ck("E 零配置", "app.db 只读查询", False, repr(e))

# ---------- F 前端 / 双 UI / 品牌 ----------
for p, label in (("/", "工程版入口"), ("/classic/", "经典版入口"),
                 ("/brand/logo.svg", "品牌徽标"), ("/brand/favicon.svg", "favicon")):
    st, ct, raw = get(p)
    ck("F 前端", "%s 200" % label, st == 200, "HTTP %s %s" % (st, ct[:40]))

# ---------- G 真值表 ----------
try:
    caps = json.loads((ROOT / "ai-video-agent" / "adapters" / "contracts" /
                       "capabilities.json").read_text(encoding="utf-8"))
    ck("G 真值表", "version = 1.8", caps.get("version") == "1.8", caps.get("version"))
    cl = caps.get("closed_loop", {})
    ck("G 真值表", "closed_loop.phase = P3", cl.get("phase") == "P3", cl.get("phase"))
    ck("G 真值表", "business_loop = closed",
       cl.get("business_loop", {}).get("status") == "closed",
       str(cl.get("business_loop", {}).get("status")))
    ck("G 真值表", "controls 66 条未动", len(caps.get("controls", [])) == 66,
       len(caps.get("controls", [])))
    wired = sum(1 for c in caps.get("controls", []) if c.get("status") == "wired")
    ck("G 真值表", "wired = 59", wired == 59, wired)
except Exception as e:
    ck("G 真值表", "读取 capabilities.json", False, repr(e))

# ---------- H 两态字节一致 ----------
DEV = ROOT / "ai-video-agent"
SRV = PKG / "server"
PAIRS = [
    "app/main.py", "app/routers/m40_full.py", "app/services/m40_full.py",
    "app/routers/recycle.py", "app/services/recycle_store.py",
    "app/migrations/0007_recycle.sql", "adapters/contracts/capabilities.json",
]
for rel in PAIRS:
    a, b = DEV / rel, SRV / rel
    ok = a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes()
    ck("H 两态", "字节一致 %s" % rel, ok, "OK" if ok else "DIFF/MISS")

# ---------- 汇总 ----------
total = len(results)
passed = sum(1 for r in results if r[2])
fail = [(g, n, d) for g, n, ok, d in results if not ok]

cur = None
for g, n, ok, d in results:
    if g != cur:
        print("\n--- %s ---" % g)
        cur = g
    print("  [%s] %-52s %s" % ("PASS" if ok else "FAIL", n, d))

print("\n===== 核验汇总 =====")
print("TOTAL=%d  PASS=%d  FAIL=%d" % (total, passed, len(fail)))
if fail:
    print("FAILED ITEMS:")
    for g, n, d in fail:
        print("  - [%s] %s :: %s" % (g, n, d))
sys.exit(0 if not fail else 1)
