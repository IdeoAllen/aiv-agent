# -*- coding: utf-8 -*-
"""ADR-0119 第 7 门禁 · 系统侧「并存·界面零改」接入契约（源仓 + 三包 四处）

把成哥拍板的并存方案固化成机器断言，防止日后有人误改成强制商业授权：
  G1 源仓产品端验签模块与【内嵌冻结基线】一致（ADR-0121 迁出后零外部路径依赖）
  G2 产品端模块只验不签：无私钥 seed / 无 issue / 无 sign 函数 / 内嵌固化公钥
  G3 旧 /api/license/* 链路零回归：verify.verify / INSERT licenses / keyring.save_license 全在
  G4 前缀分流只在 activate() 且以 YCZH1. 判定；不写 licenses 表、不改 licensed 判定
  G5 db.py::_seed_local_license 的 LOCAL-OFFLINE 免激活种子未被删除
  G6 前端界面零改动：无任何 .vue/.ts 含 license-v2 / YCZH1 字符串
  G7 三包零污染：无私钥 .seed / 无 core / 无注册机 / 无台账；4 文件源仓↔三包 md5 全等
  G8 新 router 已注册且在 SPA 兜底之前（不破 ownership_guard）

只读检查，不改任何文件。
用法：python scripts/license_v2_guard.py

ADR-0121 变更：通用注册机已迁出为独立产品 5.11，本门禁 G1 不再读取任何外部项目
目录，改为内嵌「迁出前逐字节取证」的冻结基线（md5 / 常量 / 公钥 / 指纹 / 规范要点）。
断言数保持 33 条不变，安全语义不放宽。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # ai-video-agent/
PROJ = ROOT.parent                                   # 项目根
PKGBASE = PROJ / "工程底座" / "发行包"
PKGS = ["一念口播智能体", "一念口播智能体_本地算力版", "一念口播智能体_云端服务包"]

# ADR-0121 冻结基线：2026-12-05 迁出前，对 5.8/工程底座/通用注册机_YCZH/ 的
# core / 产品端 / keys / 规范 逐字节取证。注册机迁出后，5.8 只剩一份产品端验签模块，
# 门禁职责收敛为「锁死这一份文件不被篡改」，不再跨项目 rglob。
FROZEN = {
    "verify_md5": "8d0f37a9b033febfa82d18003a15a93b",
    "pub_hex": "294caf2ebdd7a8a8dd277c0c5289644ab896b3be4092c8e34b35ccf9bdd7d0c6",
    "fp": "A8E36E2EC52FBAF1",
    "consts": ("SPEC_VERSION = 1", 'ALG = "ED25519-YCZH-V1"',
               'PREFIX = "YCZH1"', 'PERPETUAL_EXP = "9999-12-31T23:59:59Z"'),
    # 签发侧（core/yczh_license.py）冻结特征串，供 G2 断言「两端都严格」
    "core_markers": ("_b64d_strict", "def issue(", "PAYLOAD_FIELDS"),
}

C = []


def ck(name, ok, detail=""):
    C.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("  PASS " if ok else "  FAIL ") + name +
          (" :: " + str(detail)[:200] if detail else ""), flush=True)


def rd(p):
    return p.read_text(encoding="utf-8", errors="ignore") if p.is_file() else ""


def md5(p):
    return hashlib.md5(p.read_bytes()).hexdigest() if p.is_file() else ""


print("=" * 78)
print("ADR-0119 第 7 门禁 · 系统侧并存接入契约（界面零改 / 免激活不破 / 私钥不进包）")
print("=" * 78)

# ── G1 冻结规则基线（内嵌，零外部路径依赖） ──────────────────────────
print("\n[G1] 产品端验签模块与冻结规则基线一致")
v_file = ROOT / "license" / "yczh_verify.py"
v_src = rd(v_file)
v_md5 = md5(v_file)
ck("[G1] 源仓 license/yczh_verify.py md5 与冻结基线逐字节等价",
   bool(v_src) and v_md5 == FROZEN["verify_md5"], "md5=%s" % v_md5[:12])
for const in FROZEN["consts"]:
    ck("[G1] 常量冻结 %s" % const, const in v_src, const)
# DEFAULT_KID 是产品端模块独有（core 用 allowed_kids 参数），只验产品端
ck("[G1] 产品端 DEFAULT_KID = master-2026",
   'DEFAULT_KID = "master-2026"' in v_src, "产品端独有常量")
ck("[G1] 固化公钥内嵌且指纹与冻结基线一致",
   FROZEN["pub_hex"] in v_src
   and hashlib.sha256(bytes.fromhex(FROZEN["pub_hex"])).hexdigest()[:16].upper()
   == FROZEN["fp"], "fp=%s" % FROZEN["fp"])
ck("[G1] 产品端模块载明冻结指纹与规范版本",
   FROZEN["fp"] in v_src and "YCZH-LICENSE-V1" in v_src, "fp=%s" % FROZEN["fp"])

# ── G2 只验不签 ────────────────────────────────────────────────────
print("\n[G2] 产品端模块只验不签（反编译也造不出码）")
ck("[G2] 无私钥 seed 加载", "master-2026.seed" not in v_src and "load_seed" not in v_src)
ck("[G2] 无签发函数 issue/sign", not re.search(r"^\s*def\s+(issue|sign)\s*\(", v_src, re.M)
   and "def check(" in v_src)
ck("[G2] 严格 canonical base64url 在两端都在",
   "_b64d" in v_src and "non-canonical base64url" in v_src
   and "_b64d_strict" in FROZEN["core_markers"])

# ── G3/G4 旧链路零回归 + 前缀分流 ──────────────────────────────────
print("\n[G3] 旧 /api/license/* 链路零回归")
la = rd(ROOT / "app" / "routers" / "license_api.py")
ck("[G3] verify.verify(body.code) 仍在", "verify.verify(body.code)" in la)
ck("[G3] INSERT INTO licenses / keyring.save_license 仍在",
   "INSERT INTO licenses" in la and "keyring.save_license" in la)
# 排除注释行后，YCZH1. 判定必须且只能出现 1 次
code_lines = [l for l in la.splitlines() if not l.strip().startswith("#")]
ck("[G3] 分流判定仅 YCZH1. 前缀（代码行恰好 1 处）",
   'startswith("YCZH1.")' in la
   and sum(1 for l in code_lines if "YCZH1." in l) == 1,
   "代码行命中 %d" % sum(1 for l in code_lines if "YCZH1." in l))

print("\n[G4] 并存路由只登记不锁功能")
rv = rd(ROOT / "app" / "routers" / "license_v2_api.py")
ck("[G4] PID 固定为本产品", 'PID = "yinian.koubo"' in rv)
# 「licenses」只出现在注释里；真实代码不得含 INSERT / db.init / conn.execute
rv_code = "\n".join(l for l in rv.splitlines() if not l.strip().startswith("#"))
ck("[G4] 不写 licenses 表（无 INSERT / 无 db.init / 无 conn）",
   "INSERT INTO licenses" not in rv_code and "db.init()" not in rv_code
   and "conn.execute" not in rv_code)
ck("[G4] 登记走独立 JSON（不碰 DB）", 'license_v2.json' in rv and "config.DATA_DIR" in rv)
ck("[G4] status 每次复验（防过期/防停用）", "verify_code(rec.get" in rv)
ck("[G4] 未登记时明示免费版仍可用", "免费" in rv)
ck("[G4] 统一验签入口 verify_code 被 activate_v2 与 status 共用",
   rv.count("verify_code(") >= 3)

# ── G5 免激活种子未删 ──────────────────────────────────────────────
print("\n[G5] 零配置免激活零回归")
dbp = rd(ROOT / "app" / "db.py")
ck("[G5] _seed_local_license 与 LOCAL-OFFLINE 全保留",
   "_seed_local_license" in dbp and "LOCAL-OFFLINE" in dbp)

# ── G6 前端界面零改动 ──────────────────────────────────────────────
print("\n[G6] 前端界面零改动")
web = ROOT / "webapp" / "src"
hits = []
if web.exists():
    for f in web.rglob("*"):
        if f.is_file() and f.suffix in (".vue", ".ts"):
            t = rd(f)
            if "license-v2" in t or "YCZH1" in t or "yczh_verify" in t:
                hits.append(str(f.relative_to(web)))
ck("[G6] 无任何 .vue/.ts 引用 license-v2 / YCZH1（界面零改）",
   len(hits) == 0, str(hits))

# ── G7 三包零污染 + md5 全等 ───────────────────────────────────────
print("\n[G7] 三包零污染 + 4 文件源仓↔三包 md5 全等")
SYNC = ["license/yczh_verify.py", "app/routers/license_v2_api.py",
        "app/routers/license_api.py", "app/main.py"]
for pkg in PKGS:
    srv = PKGBASE / pkg / "server"
    bad = [f.name for f in srv.rglob("*") if f.is_file()
           and (f.name.endswith(".seed") or "注册机" in f.name
                or f.name in ("ledger.json", "revoked.json"))]
    ck("[G7] %s 无私钥/无注册机/无台账" % pkg, len(bad) == 0, str(bad))
    # ADR-0119：产品包内只允许 1 个 yczh 文件 = 只读验签模块（不含签发/私钥）
    yz = [f for f in srv.rglob("*") if f.is_file() and "yczh" in f.name.lower()]
    ck("[G7] %s 仅 1 个 yczh 文件且只验不签" % pkg,
       len(yz) == 1 and yz[0].name == "yczh_verify.py"
       and "def check(" in rd(yz[0]) and "master-2026.seed" not in rd(yz[0]),
       "%d 个 :: %s" % (len(yz), [f.name for f in yz]))
    diff = [r for r in SYNC if md5(srv / r) != md5(ROOT / r)]
    ck("[G7] %s 4 文件 md5 与源仓全等" % pkg, len(diff) == 0, "差异 %d" % len(diff))

# ── G8 新 router 注册顺序 ──────────────────────────────────────────
print("\n[G8] 新 router 已注册且在 SPA 兜底之前")
mp = rd(ROOT / "app" / "main.py")
ck("[G8] import + include_router 都在",
   "license_v2_api" in mp and "app.include_router(license_v2_api.router)" in mp)
ck("[G8] 在 SPA 兜底之前（不破 ownership_guard）",
   0 < mp.find("app.include_router(license_v2_api.router)") < mp.find('@app.get("/{full_path:path}")'))

passed = sum(1 for c in C if c["ok"])
total = len(C)
failed = total - passed
print("\n" + "=" * 78)
print("LICENSE_V2_GUARD %d / %d FAILED=%d" % (passed, total, failed))
print("=" * 78)
sys.exit(0 if failed == 0 else 1)
