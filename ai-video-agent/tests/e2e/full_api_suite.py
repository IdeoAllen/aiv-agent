"""全工程接口层自动化测试（纯标准库，无需 pytest / requests）。

用法：
    python tests/e2e/full_api_suite.py
    python tests/e2e/full_api_suite.py --base http://127.0.0.1:8765

设计原则：
- 只读为主；写操作仅限「可清理」的项目 CRUD，不污染素材/灵感/批次等不可删数据；
- 任何检查失败只记录、不中断，最后统一汇总并返回非 0 退出码；
- 与《测试用例-全工程功能-20261216.md》编号对应，便于回填结果。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ACCOUNT = os.environ.get("AIV_TEST_ACCOUNT", "review_v9")
PASSWORD = os.environ.get("AIV_TEST_PASSWORD", "ReviewV9!2026")

RESULTS: list[tuple[str, bool, str]] = []


def check(case: str, name: str, cond: bool, detail: str = "") -> bool:
    ok = bool(cond)
    RESULTS.append((case, ok, detail))
    tag = "PASS" if ok else "FAIL"
    line = f"[{tag}] {case:8} {name}"
    if detail and not ok:
        line += f"  -> {detail}"
    print(line)
    return ok


def http(base: str, method: str, path: str, body=None, timeout: int = 15):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        base + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            text = raw.decode("utf-8", errors="replace")
            try:
                return r.status, json.loads(text)
            except Exception:
                return r.status, text
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(text or "{}")
        except Exception:
            return e.code, text
    except Exception as e:  # 连接失败等
        return 0, {"_error": str(e)}


def css_bundle_has(needles: tuple[str, ...]) -> tuple[bool, str]:
    """在全部构建产物 CSS 中查找关键字（样式可能被拆到懒加载 chunk）。"""
    assets = ROOT / "app" / "web_dist" / "assets"
    if not assets.is_dir():
        return False, "web_dist/assets 不存在"
    for css in assets.glob("*.css"):
        text = css.read_text(encoding="utf-8", errors="ignore")
        if all(n in text for n in needles):
            return True, css.name
    return False, "未在任一 CSS 中找到目标规则"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("AIV_TEST_BASE", "http://127.0.0.1:8765"))
    args = ap.parse_args()
    base = args.base.rstrip("/")
    print(f"== 目标服务 {base} ==")

    # ---------- A. 服务与健康 ----------
    s, h = http(base, "GET", "/api/health")
    check("ENV-02", "health 200 且 ok=true", s == 200 and isinstance(h, dict) and h.get("ok"), f"{s} {h}")
    stages = h.get("stages") if isinstance(h, dict) else None
    want = ["asr", "rewrite", "title", "tts", "avatar", "editor", "cover", "publisher"]
    check("ENV-02", "8 个 stage 全部加载", stages == want, str(stages))

    s, h = http(base, "GET", "/api/health/core-modules")
    cm = h if isinstance(h, dict) else {}
    check("ENV-03", "核心模块自检结构完整",
          s == 200 and all(k in cm for k in ("orchestration", "tts", "lipsync")),
          f"{s} keys={list(cm)[:6]}")

    s, h = http(base, "GET", "/api/health/engines")
    check("ENV-04", "引擎自检可达（self_reachable）",
          s == 200 and isinstance(h, dict) and h.get("self_reachable") is True, f"{s} {h}")

    s, oa = http(base, "GET", "/openapi.json")
    n_paths = len(oa.get("paths", {})) if isinstance(oa, dict) else 0
    check("ENV-05", "OpenAPI 路由完整（>=120 条）", s == 200 and n_paths >= 120, f"{s} paths={n_paths}")

    # ---------- B. 授权 ----------
    s, lic = http(base, "GET", "/api/license/status")
    check("AUTH-07", "授权状态可读", s == 200 and isinstance(lic, dict), f"{s} {lic}")
    s2, mb1 = http(base, "GET", "/api/license/machine-id")
    _s3, mb2 = http(base, "GET", "/api/license/machine-id")
    check("AUTH-08", "机器码稳定可读",
          s2 == 200 and isinstance(mb1, dict) and mb1 == mb2, f"{mb1} vs {mb2}")
    s, _ = http(base, "GET", "/api/license/product")
    check("AUTH-07", "授权产品信息可读", s == 200, str(s))

    # ---------- C. 登录 ----------
    s, lg = http(base, "POST", "/api/auth/login-account",
                 {"username": ACCOUNT, "password": PASSWORD})
    token = lg.get("token") if isinstance(lg, dict) else None
    check("AUTH-01", "账号密码登录成功并下发 token", s == 200 and bool(token), f"{s} {lg}")
    s, bad = http(base, "POST", "/api/auth/login-account",
                  {"username": ACCOUNT, "password": "wrong-password-123"})
    check("AUTH-02", "错误密码被拒（400）", s == 400, f"{s} {bad}")
    if token:
        s, me = http(base, "GET", f"/api/auth/me?token={token}")
        user = (me or {}).get("user") if isinstance(me, dict) else None
        check("AUTH-04", "token 可换取当前用户",
              s == 200 and isinstance(user, dict) and user.get("account") == ACCOUNT, f"{s} {me}")
        s, _ = http(base, "POST", f"/api/auth/logout?token={token}")
        check("AUTH-12", "退出登录成功", s == 200, str(s))
    else:
        check("AUTH-04", "token 可换取当前用户", False, "登录未拿到 token")
        check("AUTH-12", "退出登录成功", False, "登录未拿到 token")

    # ---------- D. 档位与计费 ----------
    s, tiers = http(base, "GET", "/api/tiers")
    items = (tiers or {}).get("items") if isinstance(tiers, dict) else None
    codes = {t.get("code"): t.get("unit_price_cents") for t in items} if items else {}
    check("PAY-02", "三档齐全且价格正确",
          codes == {"ordinary": 500, "enhanced": 1500, "high_quality": 3500}, str(codes))
    check("PAY-02", "档位带余额字段",
          bool(items) and all(isinstance(t.get("balance"), dict) for t in items), str(items)[:200])
    s, unpaid = http(base, "GET", "/api/tiers/unpaid")
    check("PAY-07", "待支付接口结构正确",
          s == 200 and isinstance(unpaid, dict) and "count" in unpaid, f"{s} {unpaid}")
    s, credit = http(base, "GET", "/api/credits")
    check("PAY-10", "积分接口可读", s == 200 and isinstance(credit, dict), f"{s} {credit}")

    # ---------- E. 素材库 ----------
    s, cat = http(base, "GET", "/api/media/catalog")
    cat = cat if isinstance(cat, dict) else {}
    counts = {k: len(cat.get(k) or []) for k in ("voices", "fonts", "bgm", "cover_templates")}
    clip = len((cat.get("templates") or {}).get("clip") or [])
    counts["clip"] = clip
    check("MED-02", "素材数量与基线一致",
          counts.get("voices") == 12 and counts.get("fonts") == 5
          and counts.get("bgm") == 8 and counts.get("cover_templates") == 3 and clip == 7,
          str(counts))
    s, _ = http(base, "GET", "/api/media/state")
    check("MED-16", "素材状态可读", s == 200, str(s))
    s, _ = http(base, "GET", "/api/media/templates")
    check("MED-11", "模板接口可读", s == 200, str(s))

    # ---------- F. 项目 CRUD（可清理） ----------
    pid = ""
    s, proj = http(base, "POST", "/api/projects", {"title": "__AUTO_TEST__临时项目"})
    pid = (proj or {}).get("id") if isinstance(proj, dict) else ""
    check("PRJ-02", "新建项目成功", s == 200 and bool(pid), f"{s} {proj}")
    if pid:
        s, got = http(base, "GET", f"/api/projects/{pid}")
        check("PRJ-04", "按 ID 读取项目", s == 200 and isinstance(got, dict), f"{s} {got}")
        s, _ = http(base, "PATCH", f"/api/projects/{pid}", {"title": "__AUTO_TEST__已改名"})
        s2, got2 = http(base, "GET", f"/api/projects/{pid}")
        title = (got2 or {}).get("title") if isinstance(got2, dict) else ""
        if not title and isinstance(got2, dict):
            title = (got2.get("project") or {}).get("title", "")
        check("PRJ-06", "重命名项目生效", s == 200 and title == "__AUTO_TEST__已改名", f"{s} title={title}")
        s, dup = http(base, "POST", f"/api/projects/{pid}/duplicate")
        did = ""
        if isinstance(dup, dict):
            did = dup.get("id") or dup.get("project_id") or ""
        check("PRJ-05", "复制项目生成新 ID", s == 200 and bool(did) and did != pid, f"{s} {dup}")
        if did:
            http(base, "DELETE", f"/api/projects/{did}")
        s, _ = http(base, "DELETE", f"/api/projects/{pid}")
        check("PRJ-07", "删除项目成功", s == 200, str(s))
        s, _ = http(base, "GET", f"/api/projects/{pid}")
        check("PRJ-11", "删除后访问返回 404", s == 404, str(s))

    s, plist = http(base, "GET", "/api/projects")
    check("PRJ-01", "项目列表可读", s == 200, str(s))

    # ---------- G. 任务调度（只读） ----------
    s, jobs = http(base, "GET", "/api/jobs")
    check("JOB-02", "任务列表可读", s == 200, str(s))
    s, _ = http(base, "GET", "/api/jobs/events/history")
    check("JOB-11", "任务事件历史可读", s == 200, str(s))

    # ---------- H. 模型与引擎 ----------
    for path, case, name in [
        ("/api/models/list", "ENG-01", "模型列表"),
        ("/api/models/capability", "ENG-02", "能力探测"),
        ("/api/models/local-probe", "ENG-03", "本地模型探测"),
        ("/api/models/providers", "ENG-04", "Provider 列表"),
        ("/api/models/llm-status", "ENG-05", "LLM 状态"),
    ]:
        s, _ = http(base, "GET", path)
        check(case, f"{name}可读", s == 200, str(s))

    # ---------- I. 数据复盘 / 回收站 / 灵感 / 手机端 ----------
    for path, case, name in [
        ("/api/metrics/summary", "DAT-01", "指标总览"),
        ("/api/metrics/stages/avatar", "DAT-02", "分 stage 指标"),
        ("/api/metrics/benchmark", "DAT-04", "指标基准"),
        ("/api/publish-metrics/health", "DAT-05", "发布数据健康"),
        ("/api/publish-metrics/list", "DAT-05", "发布数据列表"),
        ("/api/recycle/health", "DAT-07", "回收站健康"),
        ("/api/recycle/list", "DAT-08", "回收站列表"),
        ("/api/recycle/leaderboard", "DAT-08", "回收站排行"),
    ]:
        s, _ = http(base, "GET", path)
        check(case, f"{name}可读", s == 200, str(s))

    s, insp = http(base, "POST", "/api/inspirations", {"raw_text": ""})
    check("DAT-09", "灵感库空输入被拒（400）",
          s == 400, f"{s} {insp}")
    s, _ = http(base, "GET", "/api/inspirations")
    check("DAT-10", "灵感库列表可读", s == 200, str(s))

    s, mb = http(base, "POST", "/api/mobile/batches", {"source": ""})
    check("MOB-03", "手机端空批次被拒（400）", s == 400, f"{s} {mb}")
    s, _ = http(base, "GET", "/api/mobile/batches")
    check("MOB-02", "手机端批次列表可读", s == 200, str(s))

    # ---------- J. 前端产物与安全 ----------
    s, html = http(base, "GET", "/")
    check("ENV-07", "工程版首页 200", s == 200, str(s))
    s, classic = http(base, "GET", "/classic/")
    check("ENV-07", "经典版首页 200", s == 200, str(s))
    css_ok, css_detail = css_bundle_has(("select option", "241635", "4a3570"))
    check("PAY-01", "下拉框深底样式已进入构建产物", css_ok, css_detail)

    s, body = http(base, "GET", "/artifacts/..%2F..%2Fdata%2Fapp.db")
    blocked = s in (400, 403, 404) or (isinstance(body, dict) and "_error" in body)
    check("EX-07", "路径穿越被阻止", blocked, f"{s} {str(body)[:80]}")

    # ---------- K. 经典版接口 ----------
    for path, case, name in [
        ("/version/", "CLS-01", "版本接口"),
        ("/background_music/", "CLS-08", "背景音乐列表"),
        ("/video/clip_template/", "CLS-08", "剪辑模板列表"),
        ("/config/", "CLS-10", "配置读取"),
    ]:
        s, _ = http(base, "GET", path)
        check(case, f"经典版{name}可读", s == 200, str(s))

    # ---------- 汇总 ----------
    total = len(RESULTS)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = total - passed
    print("\n" + "=" * 56)
    print(f"接口层自动化结果：{passed}/{total} 通过，{failed} 失败")
    if failed:
        print("失败清单：")
        for case, ok, detail in RESULTS:
            if not ok:
                print(f"  - {case}: {detail[:160]}")
    print("=" * 56)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
