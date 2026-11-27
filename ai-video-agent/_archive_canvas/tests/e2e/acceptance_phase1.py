"""一期端到端验收（真机联调，可复跑）。

覆盖：静态托管 / health / 管理员真码激活 / E1 坏码 / 授态 /
      建图 → 离线示例运行 → job 聚合 succeeded + 10 个 node_runs。

用法：
  set AIV_PORT=18766
  python -m uvicorn app.main:app --host 127.0.0.1 --port %AIV_PORT%
  python tests/e2e/acceptance_phase1.py
环境变量 AIV_BASE 可覆盖基址，默认 http://127.0.0.1:18766。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASE = os.environ.get("AIV_BASE", "http://127.0.0.1:18766")
PASS, FAIL = [], []


def http(method: str, path: str, body=None, timeout=10):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8")
        try:
            return r.status, json.loads(raw)
        except json.JSONDecodeError:
            return r.status, raw


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name} {detail}")


def wait_health() -> bool:
    for _ in range(25):
        try:
            s, j = http("GET", "/api/health", timeout=2)
            if s == 200 and isinstance(j, dict) and j.get("ok"):
                return True
        except Exception:
            time.sleep(0.4)
    return False


def main() -> int:
    print(f"=== 一期验收 @ {BASE} ===")
    check("服务 health 就绪", wait_health())

    # 1) 静态托管（vite build 产物由 FastAPI 提供）
    print("\n=== 1. 静态托管 ===")
    try:
        s, idx = http("GET", "/")
        check("GET / 返回 200", s == 200)
        check("首页含 React 挂载点", isinstance(idx, str) and 'id="root"' in idx)
        check("首页引用构建产物 assets", isinstance(idx, str) and "/assets/" in idx)
    except Exception as e:
        check("GET / 可达", False, str(e))
    try:
        req = urllib.request.Request(BASE + "/", method="HEAD")
        with urllib.request.urlopen(req, timeout=5) as r:
            pass
    except Exception:
        pass

    # 2) 契约与配置
    print("\n=== 2. 契约 / 预设 / 模型管理 ===")
    s, nd = http("GET", "/api/graphs/node-defs")
    check("节点定义表可读", s == 200 and len(nd.get("items", {})) >= 23,
          f"types={len(nd.get('items', {})) if isinstance(nd, dict) else 0}")
    s, pr = http("GET", "/api/graphs/presets")
    check("预设管线可读", s == 200 and "default_pipeline" in pr.get("items", []),
          str(pr.get("items", []))[:60])
    s, pv = http("GET", "/api/models/providers")
    check("服务商清单 5 家", s == 200 and len(pv.get("items", [])) == 5)

    # 3) 授权门：真码激活 + 坏码 E1 + 状态
    print("\n=== 3. 管理员激活门（真码） ===")
    from license import machine_id, issue, ledger_admin
    fp = machine_id.machine_fingerprint()
    s, mid = http("GET", "/api/license/machine-id")
    check("机器码 32 位且与本机一致",
          s == 200 and len(mid.get("machine_fp", "")) == 32 and mid["machine_fp"] == fp,
          mid.get("machine_fp", ""))

    code = issue.issue(machine_fp=fp, license_id="LIC-ACCEPT-001", days=3650)
    ledger_admin.record(machine_fp=fp, license_id="LIC-ACCEPT-001",
                        tier="buyout", note="一期验收自动签发")
    s, act = http("POST", "/api/license/activate", {"code": code})
    check("真码激活成功", s == 200 and act.get("ok") is True,
          act.get("message", ""))
    s, stt = http("GET", "/api/license/status")
    check("授权状态 activated", s == 200 and stt.get("activated") is True,
          f"tier={stt.get('tier')}")
    s, bad = http("POST", "/api/license/activate", {"code": "not.a.valid.code"})
    check("坏码仍返回 E1", s == 200 and bad.get("error_code") == "E1",
          bad.get("error_code", ""))

    # 4) 建图 → 离线示例运行 → 聚合结果
    print("\n=== 4. 离线示例端到端回放 ===")
    s, g = http("POST", "/api/graphs", {"name": "一期验收画布",
                                        "preset_key": "default_pipeline"})
    gid = g.get("id") if isinstance(g, dict) else None
    check("建图成功", s == 200 and bool(gid), str(gid))
    if gid:
        s, gg = http("GET", f"/api/graphs/{gid}")
        graph = gg.get("graph", {}) if isinstance(gg, dict) else {}
        check("图含 10 节点 / 12 边",
              len(graph.get("nodes", [])) == 10 and len(graph.get("edges", [])) == 12,
              f"{len(graph.get('nodes', []))}/{len(graph.get('edges', []))}")
        s, rr = http("POST", "/api/runs",
                     {"graph_id": gid, "mode": "example", "step_ms": 0})
        check("运行启动 200", s == 200 and rr.get("ok") is True, str(rr.get("mode")))

        jid, job = None, {}
        for _ in range(30):
            try:
                _, jobs = http("GET", "/api/runs/jobs")
                items = [j for j in (jobs.get("items", []) if isinstance(jobs, dict) else [])
                         if j.get("graph_id") == gid]
                if items:
                    jid = items[0]["id"]
                    _, job = http("GET", f"/api/runs/{jid}")
                    agg = (job.get("job") or {}).get("aggregate_state")
                    if agg in ("succeeded", "failed", "cancelled"):
                        break
            except Exception:
                pass
            time.sleep(0.3)
        check("按 graph_id 定位到本次 job", bool(jid) and
              (job.get("job") or {}).get("graph_id") == gid, str(jid))
        check("job 聚合 succeeded",
              (job.get("job") or {}).get("aggregate_state") == "succeeded",
              str((job.get("job") or {}).get("aggregate_state")))
        runs = job.get("node_runs", [])
        check("10 个节点运行记录", len(runs) == 10, f"count={len(runs)}")
        # 第二次跑会命中缓存（state=cached），两者都算成功
        check("全部节点成功（succeeded / cached）",
              all(r.get("state") in ("succeeded", "cached") for r in runs))
        check("缓存命中与 state 标记一致",
              all((r.get("state") == "cached") == bool(r.get("cache_hit")) for r in runs))
        check("算力来源已落库（含缓存命中）",
              all(r.get("profile_source") for r in runs))
        check("示例 profile=example（零网络）",
              any(r.get("profile_source") == "example" for r in runs),
              str({r.get("profile_source") for r in runs}))
        ev = job.get("events", [])
        check("ProgressEvent 带 node_id",
              all("node_id" in e for e in ev) if ev else True,
              f"events={len(ev)}")

        http("DELETE", f"/api/graphs/{gid}")

    print("\n" + "=" * 48)
    print(f"RESULT: {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        for f in FAIL:
            print("  FAILED:", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
