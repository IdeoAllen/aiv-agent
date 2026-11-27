"""后端真实联调冒烟：起真实 uvicorn :8765，打 HTTP + 连真实 WS。

不依赖 fastapi.testclient / httpx2，只用 uvicorn + urllib + websockets。
运行：python tests/e2e/smoke_backend.py
退出码 0 = 全部通过；非 0 = 有断言失败。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 完全隔离：用临时数据目录，不读写用户真实的 data/（app.db / keystore 不污染）
_TMP = Path(tempfile.mkdtemp(prefix="aiv-smoke-"))
for sub in ("presets", "examples", "canvases"):
    (_TMP / sub).mkdir(parents=True, exist_ok=True)
_shutil_src = ROOT / "data"
for sub in ("presets", "examples"):
    src = _shutil_src / sub
    if src.exists():
        for f in src.rglob("*"):
            if f.is_file():
                dst = _TMP / sub / f.relative_to(src)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)
os.environ["AIV_DATA_DIR"] = str(_TMP)

import uvicorn
from app import config
from app.main import app

# 冒烟用独立端口，避免与用户本机已占用的 :8765 冲突（不 kill 任何现有进程）
SMOKE_PORT = int(os.environ.get("AIV_SMOKE_PORT", "18765"))
BASE = f"http://{config.HOST}:{SMOKE_PORT}"
FAILS = []


def check(name, cond, extra=""):
    status = "PASS" if cond else "FAIL"
    print(f"  [{status}] {name} {extra}")
    if not cond:
        FAILS.append(name)


def http(method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def wait_ready(timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def main():
    config.ensure_dirs()
    cfg = uvicorn.Config(app, host=config.HOST, port=SMOKE_PORT,
                         log_level="warning", access_log=False)
    server = uvicorn.Server(cfg)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    if not wait_ready():
        print("ERROR: server not ready"); return 1

    print("\n=== 1. 健康检查 / 契约 ===")
    s, h = http("GET", "/api/health")
    check("health 200", s == 200 and h.get("ok") is True, str(h.get("migrations")))
    s, nd = http("GET", "/api/graphs/node-defs")
    check("node-defs 有 8 预置+扩展", s == 200 and len(nd.get("items", {})) >= 20,
          f"count={len(nd.get('items', {}))}")
    check("18 色连线", len(nd.get("edgePalette", [])) == 18)

    print("\n=== 2. 图 CRUD / 校验 / 导入导出 ===")
    s, p = http("GET", "/api/graphs/presets")
    check("presets 含 default_pipeline", "default_pipeline" in p.get("items", []))
    s, g = http("POST", "/api/graphs", {"name": "冒烟测试画布"})
    check("create 200", s == 200, f"status={s}")
    gid = g.get("id", "")
    check("图有 10 节点 12 边", len(g.get("graph", {}).get("nodes", [])) == 10
          and len(g.get("graph", {}).get("edges", [])) == 12)
    s, g2 = http("GET", f"/api/graphs/{gid}")
    check("读回一致", s == 200 and g2["id"] == gid)
    s, bad = http("POST", "/api/graphs/import", {"schema_version": "9.9"})
    check("高版本导入被拒", s == 200 and bad.get("ok") is False)

    print("\n=== 3. 模型管理（不发请求） ===")
    s, pr = http("GET", "/api/models/providers")
    check("providers 5 家", len(pr.get("items", [])) == 5)
    s, tc = http("POST", "/api/models/test-connection", {"provider": "volcengine"})
    check("测试连接不发请求", tc.get("sent_request") is False)
    check("未配 Key 引导去配置", tc.get("action") == "guide_to_configure")
    s, cf = http("POST", "/api/models/config",
                 {"provider": "volcengine", "api_key": "demo-key-123"})
    check("保存 Key 本地加密", cf.get("key_configured") is True)
    s, tc2 = http("POST", "/api/models/test-connection", {"provider": "volcengine"})
    check("配后不发请求仍成立", tc2.get("sent_request") is False
          and tc2.get("ok") is True)

    print("\n=== 4. 激活门 E1–E5 ===")
    s, mid = http("GET", "/api/license/machine-id")
    check("机器码 32 位", len(mid.get("machine_fp", "")) == 32)
    s, ac = http("POST", "/api/license/activate", {"code": "bad.code"})
    check("坏码返回 E1", ac.get("error_code") == "E1", str(ac.get("message")))
    s, st = http("GET", "/api/license/status")
    check("未激活状态", st.get("activated") is False)

    print("\n=== 5. 离线示例运行 + WS 六态 ===")
    from websockets.sync.client import connect
    received = []
    try:
        with connect(f"ws://{config.HOST}:{SMOKE_PORT}/ws/progress",
                     open_timeout=5) as ws:
            s, rr = http("POST", "/api/runs",
                         {"graph_id": gid, "mode": "example", "step_ms": 0})
            check("run 启动 200", s == 200 and rr.get("mode") == "example")
            # 收到 10 个节点的 succeeded 后再收尾（10 节点 × 3 事件 = 30，留余量）
            deadline = time.time() + 10
            while time.time() < deadline:
                try:
                    msg = ws.recv(timeout=0.5)
                    received.append(json.loads(msg))
                    evs_now = [e for e in received if e.get("type") == "ProgressEvent"]
                    if sum(1 for e in evs_now if e["state"] == "succeeded") >= 10:
                        break
                except Exception:
                    pass
    except Exception as e:
        check("WS 连接", False, str(e))

    evs = [e for e in received if e.get("type") == "ProgressEvent"]
    check("收到 ProgressEvent", len(evs) > 0, f"count={len(evs)}")
    check("事件带 node_id/graph_id", all("node_id" in e and "graph_id" in e
                                         for e in evs))
    check("六态含 running/succeeded",
          {"running", "succeeded"} <= {e["state"] for e in evs})
    check("示例 profile=example", any(e.get("profile") == "example"
                                      for e in evs))

    s, jobs = http("GET", "/api/runs/jobs")
    check("jobs 有记录", len(jobs.get("items", [])) > 0)
    if jobs.get("items"):
        jid = jobs["items"][0]["id"]
        # 等后台 worker 收尾（单 worker 串行，轮询聚合态）
        js = {}
        for _ in range(30):
            s, js = http("GET", f"/api/runs/{jid}")
            if js.get("job", {}).get("aggregate_state") in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.1)
        check("job 聚合成功", js.get("job", {}).get("aggregate_state") == "succeeded",
              str(js.get("job", {}).get("aggregate_state")))
        runs = js.get("node_runs", [])
        check("10 个 node_runs", len(runs) == 10, f"count={len(runs)}")
        check("全部 succeeded", all(r["state"] == "succeeded" for r in runs))

    print("\n=== 6. 清理 ===")
    s, _ = http("DELETE", f"/api/graphs/{gid}")
    check("delete 200", s == 200)

    server.should_exit = True
    t.join(timeout=5)
    shutil.rmtree(_TMP, ignore_errors=True)

    print("\n" + "=" * 46)
    if FAILS:
        print(f"FAILED: {len(FAILS)} 项 -> {FAILS}")
        return 1
    print("ALL SMOKE TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
