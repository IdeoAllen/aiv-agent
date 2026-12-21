"""线性流水线版真实服务冒烟测试（HTTP + WS，隔离临时数据目录）。

用法：python tests/e2e/smoke_backend.py
- 独立端口 18765（不碰用户 :8765 / 联调 18766）
- AIV_DATA_DIR 指向临时目录，不污染真实 data/
"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="aiv-smoke-")
os.environ["AIV_DATA_DIR"] = _tmp

import uvicorn  # noqa: E402
from app import config  # noqa: E402
from app.main import app  # noqa: E402

SMOKE_PORT = int(os.environ.get("AIV_SMOKE_PORT", "18765"))
BASE = f"http://127.0.0.1:{SMOKE_PORT}"
FAILS = []


def check(name, cond, detail=""):
    tag = "ok " if cond else "FAIL"
    print(f"[{tag}] {name}" + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def http(method, path, body=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def ws_collect(ws_url, out, stop_event):
    from websockets.sync.client import connect
    with connect(ws_url, open_timeout=5) as ws:
        out.append("connected")
        while not stop_event.is_set() or len(out) < 60:
            try:
                out.append(json.loads(ws.recv(timeout=0.5)))
            except Exception:
                if stop_event.is_set():
                    break


def main():
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=SMOKE_PORT, log_level="warning",
        access_log=False))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(50):
        time.sleep(0.2)
        try:
            http("GET", "/api/health")
            break
        except Exception:
            pass

    print("== 线性流水线冒烟 ==")
    s, h = http("GET", "/api/health")
    check("health", s == 200 and h.get("ok"), str(h))
    check("health stages 八步", h.get("stages") == list(
        ("asr", "rewrite", "title", "tts", "avatar", "editor", "cover", "publisher")),
        str(h.get("stages")))

    # 项目
    s, p = http("POST", "/api/projects", {"title": "冒烟项目"})
    check("create project", s == 200 and p.get("id"), str(p)[:120])
    pid = p["id"]
    s, pl = http("GET", "/api/projects")
    check("list projects", s == 200 and len(pl.get("items", [])) >= 1)
    s, pg = http("GET", f"/api/projects/{pid}")
    check("project stages 摘要", len(pg.get("stages", [])) == 8, str(len(pg.get("stages", []))))

    # 登录（开发态直显验证码）
    s, sc = http("POST", "/api/auth/send-code",
                 {"channel": "phone", "account": "13712345678"})
    check("send-code", s == 200 and sc.get("dev_code"), str(sc)[:120])
    s, lg = http("POST", "/api/auth/login",
                 {"channel": "phone", "account": "13712345678", "code": sc["dev_code"]})
    check("login+auto-register", s == 200 and lg.get("registered") is True, str(lg)[:120])
    s, me = http("GET", f"/api/auth/me?token={lg['token']}")
    check("me", s == 200 and me.get("user", {}).get("account") == "13712345678")

    # 模型管理
    s, ml = http("GET", "/api/models/list")
    check("models/list 八 stage", len(ml.get("items", [])) == 8)
    check("title→rewrite cover→editor",
          {i["stage"]: i["adapter"] for i in ml["items"]}["title"] == "rewrite"
          and {i["stage"]: i["adapter"] for i in ml["items"]}["cover"] == "editor")
    s, pr = http("GET", "/api/models/providers")
    check("providers", s == 200 and len(pr.get("items", [])) >= 2)

    # 资产（唯一真源 media_state）
    s, st = http("GET", "/api/media/state")
    check("media state voices", s == 200 and isinstance(st.get("voices"), list))
    check("media state avatars", s == 200 and isinstance(st.get("avatars"), list))
    s, cat = http("GET", "/api/media/catalog")
    check("media catalog", s == 200 and "items" in cat)

    # 授权
    s, mi = http("GET", "/api/license/machine-id")
    check("machine-id", s == 200 and mi.get("machine_fp"), str(mi)[:100])

    # 离线示例全流程 + WS 事件
    s, ep = http("POST", "/api/projects/example")
    check("create example project", s == 200 and ep.get("id"))
    epid = ep["id"]

    events = []
    stop = threading.Event()
    wt = threading.Thread(target=ws_collect,
                          args=(f"ws://127.0.0.1:{SMOKE_PORT}/ws/progress",
                                events, stop), daemon=True)
    wt.start()
    time.sleep(0.5)

    s, rr = http("POST", "/api/jobs", {"project_id": epid, "mode": "example"})
    check("start example run", s == 200 and rr.get("ok"), str(rr)[:120])

    deadline = time.time() + 30
    final = {}
    while time.time() < deadline:
        s, js = http("GET", f"/api/jobs?project_id={epid}")
        items = js.get("items", [])
        if items and all(i["state"] in ("succeeded", "failed") for i in items):
            final = {i["stage"]: i["state"] for i in items}
            break
        time.sleep(0.4)
    stop.set()
    check("example 8 stage 全 succeeded",
          len(final) == 8 and all(v == "succeeded" for v in final.values()),
          str(final))
    pe = [e for e in events if isinstance(e, dict)]
    check("WS 事件带 stage", len(pe) > 0 and all("stage" in e for e in pe))
    check("WS 无画布字段", all("node_id" not in e and "graph_id" not in e for e in pe))
    profiles = {e.get("profile") for e in pe}
    check("example profile=example", "example" in profiles, str(profiles))

    # 项目状态聚合回填
    s, pg2 = http("GET", f"/api/projects/{epid}")
    st = {x["stage"]: x["state"] for x in pg2.get("stages", [])}
    check("project stages 聚合 succeeded",
          len(st) == 8 and all(v == "succeeded" for v in st.values()), str(st))

    server.should_exit = True
    t.join(timeout=5)

    print("\n" + "=" * 46)
    if FAILS:
        print(f"FAILED: {len(FAILS)} -> {FAILS}")
        sys.exit(1)
    print(f"PASSED  (data dir: {_tmp})")


if __name__ == "__main__":
    main()
