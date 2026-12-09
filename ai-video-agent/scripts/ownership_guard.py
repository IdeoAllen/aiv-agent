# -*- coding: utf-8 -*-
"""ADR-0117 第 5 门禁 · 多用户资源归属静态体检。

与 brand_guard / contract_audit / template_plugin_check / release_check 并列。
默认在「源仓 + 三包 server」四处检查；前端源码只在源仓检查（不随包）。

判据口径（避免误判，全部基于只读取证后的真实代码形态）：
  · 裸挂载 = app.mount("/media-uploads" | "/media" | "/artifacts")；
    app.mount("/assets") 是 vite 构建产物白名单，不含用户数据，放行。
  · 「无裸 SELECT * FROM projects」精确定义为 **HTTP router 层**：
    app/routers/*.py 内的 projects 查询必须带 identity.pred_where() / pred_and()。
    app/services/*.py 内按 id 查单条属内部服务层，由入口 assert_project 兜底，
    不计裸查，仅登记说明（见 NOTES）。
  · 单机零配置态：AIV_MULTI_USER 默认关闭，所有 helper no-op，路径回落原全局常量。
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
SRC = ROOT / "ai-video-agent"
PKG = ROOT / "工程底座" / "发行包"
NAMES = ["一念口播智能体", "一念口播智能体_本地算力版", "一念口播智能体_云端服务包"]
PLACES = {"源仓": SRC, **{n: PKG / n / "server" for n in NAMES}}

# 四处都必须具备的特征（相对 app/ 或 adapters/ 的路径）
FEATURES = {
    "app/identity.py": {
        "need": ["AIV_MULTI_USER", "LOCAL_UID", "contextvars", "def is_multi",
                 "def bind", "def pred_where", "def pred_and", "def args",
                 "def assert_project", "def assert_job", "def assert_inspiration",
                 "def owner_value", "def state_file", "def uploads_dir",
                 "def artifacts_dir", "def chrome_profile_dir"],
        "forbid": [],
    },
    "app/migrations/0008_owner.sql": {
        "need": ["ALTER TABLE projects ADD COLUMN owner_user_id",
                 "ALTER TABLE jobs ADD COLUMN owner_user_id",
                 "ALTER TABLE voices ADD COLUMN owner_user_id",
                 "ALTER TABLE avatars ADD COLUMN owner_user_id",
                 "CREATE INDEX IF NOT EXISTS",
                 "UPDATE projects SET owner_user_id"],
        "forbid": [],
    },
    "app/routers/auth.py": {
        "need": ["def token_from_request", "def require_user", "aiv_token",
                 "sessions.json", "set_cookie", "httponly=True"],
        "forbid": [],
    },
    "app/main.py": {
        "need": ['@app.middleware("http")', "def _identity_mw", "identity.bind",
                 "_GUARD = [Depends(auth.require_user)]", "token_from_request(ws)",
                 "bus.subscribe(u)", "def _static_uid", "FileResponse",
                 '@app.get("/media-uploads/{path:path}")',
                 '@app.get("/media/{path:path}")',
                 '@app.get("/artifacts/{path:path}")'],
        "forbid": ['app.mount("/media-uploads"', 'app.mount("/media"',
                   'app.mount("/artifacts"'],
    },
    "app/routers/projects.py": {
        "need": ["def _stamp_owner", "identity.pred_where()", "identity.pred_and()",
                 "identity.assert_project(conn, pid)"],
        "forbid": [],
    },
    "app/routers/jobs.py": {
        "need": ["identity.assert_project(conn, body.project_id)",
                 "identity.assert_job(conn, job_id)", "def resume_queued",
                 "identity.bind(owner, tok)", "_worker_lock"],
        "forbid": [],
    },
    "app/routers/assets.py": {
        "need": ["def _stamp_owner", "identity.pred_where()", "identity.pred_and()"],
        "forbid": [],
    },
    "app/routers/metrics.py": {"need": ["identity.assert_project(conn, pid)"], "forbid": []},
    "app/routers/inspirations.py": {
        "need": ["identity.assert_project", "identity.assert_inspiration"], "forbid": []},
    "app/routers/publish_metrics.py": {
        "need": ["identity.assert_project"], "forbid": []},
    "app/routers/recycle.py": {"need": ["identity.assert_project"], "forbid": []},
    "app/services/events.py": {
        "need": ["owner_user_id", "def subscribe(self, uid", "self._uids", "euid"],
        "forbid": [],
    },
    "app/routers/media.py": {"need": ["identity.state_file()", "identity.uploads_dir()"], "forbid": []},
    "app/services/scheduler.py": {
        "need": ["identity.artifacts_dir()", "identity.state_file()",
                 "identity.context()", "target=ctx.run",
                 "identity.owner_value()", "owner_user_id)"],
        "forbid": ["threading.Thread(target=self._run_chain"],
    },
    "app/services/m40_full.py": {"need": ["identity.uploads_dir()", "identity.artifacts_dir()"], "forbid": []},
    "app/routers/m40_full.py": {"need": ["identity.uploads_dir()"], "forbid": []},
    "adapters/local/video_fx.py": {"need": ["identity."], "forbid": []},
    "adapters/local/tts.py": {"need": ["identity.state_file()"], "forbid": []},
    "adapters/local/publisher.py": {"need": ["identity.chrome_profile_dir()"], "forbid": []},
}

# 只在源仓检查（前端源码不随包）
SRC_ONLY = {
    "webapp/src/api/http.ts": {
        "need": ["Authorization", "Bearer ${t}", "?token=", "aiv-token"], "forbid": []},
    "webapp/src/stores/jobs.ts": {"need": ["belongs", "project_id"], "forbid": []},
}

NOTES = [
    "施工收敛：仅 projects/jobs/voices/avatars 四表加 owner_user_id；其余表靠 project_id 在 HTTP 入口反查归属，避免逐表改 scheduler SQL。",
    "app/services/*.py 内按 id 查单条项目属内部服务层，入口已 assert_project，不计裸 SQL。",
    "app.mount('/assets') 为 vite 构建产物白名单，不含用户数据，保留裸挂载。",
    "已知边界：全局聚合看板 benchmark / leaderboard / list 与未关联项目的灵感草稿未做完全归属隔离。",
    "已知边界：license/keyring.py 的 keystore 未按 uid 分片，服务器版按「共用管理员云 Key / 小 B 客户机 BYOK」保留。",
    "单机零配置态（AIV_MULTI_USER 未设）：所有 helper no-op、路径等于原全局常量、事件默认 LOCAL_UID，行为与 ADR-0116 一致。",
]

C = []


def ck(group, name, ok, detail=""):
    C.append({"group": group, "name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("  PASS " if ok else "  FAIL ") + "[%s] %s :: %s" % (group, name, str(detail)[:180]), flush=True)
    return bool(ok)


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def check_features(place, label, table):
    for rel, spec in table.items():
        t = read(place / rel)
        missing = [k for k in spec["need"] if k not in t]
        forbidden = [k for k in spec["forbid"] if k in t]
        ck("特征", "%s :: %s" % (label, rel), bool(t) and not missing and not forbidden,
           "missing=%s forbidden=%s" % (missing[:4], forbidden[:4]))


print("=" * 78)
print("ADR-0117 第 5 门禁 · 多用户资源归属静态体检（源仓 + 三包 四处）")
print("=" * 78)

for label, place in PLACES.items():
    print("\n-- %s --" % label)
    check_features(place, label, FEATURES)
    # router 层裸 SQL 专项
    rp = read(place / "app/routers/projects.py")
    lines = [l.strip() for l in rp.splitlines() if "SELECT * FROM projects" in l]
    bare = [l for l in lines if "identity.pred_where()" not in l and "identity.pred_and()" not in l]
    ck("裸SQL", "%s :: router 层无裸 SELECT * FROM projects" % label,
       bool(lines) and not bare, "lines=%d bare=%d" % (len(lines), len(bare)))
    # ADR-0117 E2E 暴露的两处缺口（子线程身份继承 / jobs owner 写入）
    sp = read(place / "app/services/scheduler.py")
    ck("身份继承", "%s :: _run_chain 用 ctx.run 继承身份（无裸线程）" % label,
       sp.count("target=ctx.run") >= 2 and "threading.Thread(target=self._run_chain" not in sp,
       "ctx_run=%d" % sp.count("target=ctx.run"))
    ck("归属", "%s :: jobs INSERT 写入 owner_user_id" % label,
       sp.count("identity.owner_value()") >= 2 and sp.count("owner_user_id)") >= 2,
       "owner_value=%d" % sp.count("identity.owner_value()"))
    # 单机零配置 no-op
    ip = read(place / "app/identity.py")
    ck("零配置", "%s :: helper 默认 no-op" % label,
       'if MULTI else ""' in ip and 'if MULTI else ()' in ip,
       'pred_where/args 回落常量')
    # 静态鉴权：三条敏感路由先于 SPA 兜底
    mp = read(place / "app/main.py")
    ck("静态", "%s :: 三条鉴权 GET 在 SPA 兜底之前" % label,
       mp.find('@app.get("/artifacts/{path:path}")') < mp.find('@app.get("/{full_path:path}")')
       and mp.find('@app.get("/media-uploads/{path:path}")') > 0,
       "artifacts_route_before_spa")

print("\n-- 源仓前端（不随包）--")
check_features(SRC, "源仓", SRC_ONLY)

print("\n-- 已知边界（如实登记，不计 FAIL）--")
for n in NOTES:
    print("  NOTE " + n)
ck("边界", "已知边界已登记 %d 条" % len(NOTES), True, "; ".join(NOTES[:2])[:120])

passed = sum(1 for c in C if c["ok"])
total = len(C)
failed = total - passed
result = {"checks": C, "notes": NOTES, "passed": passed, "total": total,
          "failed": failed, "all_ok": failed == 0}
print("\n" + "=" * 78)
print("OWNERSHIP_GUARD %s %d/%d FAILED=%d" % ("ALL_OK" if failed == 0 else "FAIL",
                                              passed, total, failed))
ap = argparse.ArgumentParser()
ap.add_argument("--json", default="")
a = ap.parse_args()
if a.json:
    Path(a.json).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
sys.exit(0 if failed == 0 else 1)
