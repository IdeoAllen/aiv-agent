"""ADR-0042 运行态实机：按 4.0 publish(C) 逐平台契约把视频号跑通。

两部分（零网络 / 零浏览器 / 零真实库）：
A. 交付包 runtime 真实子进程执行 publish_worker.py --payload（dry_run）：
   - 抖音 + 视频号双平台，逐平台各出一份 4.0 C 发布单；
   - 视频号 C.platform=shipinhao、upload_url=视频号助手真实发表页、
     connected=True、auto_publish/title/topics/cover 齐全；
   - 未接通平台（快手）如实标 connected=false，不伪造发布结果；
   - stdout 中文不乱码（UTF-8）。
B. 隔离实例 HTTP 数据闭环：example 8-stage 的 publisher → publishes 逐平台落库，
   视频号 status=package（不再 not_open），抖音 package，快手 not_open。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "工程底座" / "发行包" / "爆款口播智能体"
PY = PKG / "runtime" / "python.exe"
WORKER = PKG / "server" / "adapters" / "local" / "workers" / "publish_worker.py"
BASE = os.environ.get("ADR0042_BASE", "http://127.0.0.1:18772")

PASS, FAIL = 0, 0
results = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        results.append(f"  PASS  {name}")
    else:
        FAIL += 1
        results.append(f"  FAIL  {name}  {detail}")


def req(method: str, path: str, body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    r = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "ignore")
            return resp.status, (json.loads(raw) if raw.strip().startswith(("{", "[")) else raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "ignore")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except Exception as e:
        return -1, str(e)


# ---------------------------------------------------------------- A. 真实 worker 子进程
tmp = Path(tempfile.mkdtemp(prefix="adr0042-run-"))
clip = tmp / "成片.mp4"          # 故意用中文名，验证 UTF-8 全链路
clip.write_bytes(b"\x00\x00\x00\x18ftypmp42")
pkg_path = tmp / "发布单.json"
payload = {
    "video": str(clip), "title": "小吃店爆单秘诀竟不是秘方",
    "topics": ["餐饮", "创业", "标准化"],
    "platforms": ["douyin", "shipinhao", "kuaishou"],
    "auto_publish": False, "dry_run": True,
    "package_path": str(pkg_path),
}
env = os.environ.copy()
env["PYTHONIOENCODING"] = "utf-8"
env["PYTHONUTF8"] = "1"
p = subprocess.run(
    [str(PY), str(WORKER), "--payload", json.dumps(payload, ensure_ascii=False)],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
    timeout=60, env=env)
check("交付包 runtime 真实子进程 rc=0（worker 可执行）", p.returncode == 0,
      f"rc={p.returncode} stderr={(p.stderr or '')[:300]}")
lines = [l for l in (p.stdout or "").strip().splitlines()
         if l.strip().startswith("{") and l.strip().endswith("}")]
check("worker stdout 输出 JSON（最后一行协议）", bool(lines),
      f"stdout={(p.stdout or '')[:300]}")
out = json.loads(lines[-1]) if lines else {}
check("worker 返回 ok / dry_run / 未谎报 published",
      out.get("ok") is True and out.get("dry_run") is True
      and out.get("published") is False)

pkg = out.get("package") or {}
packages = pkg.get("packages") or []
check("发布单 schema = 4.0 publish(C) × N platforms",
      pkg.get("schema") == "4.0 publish(C) × N platforms")
check("逐平台 3 份发布单（抖音/视频号/快手）",
      len(packages) == 3
      and [x["platform"] for x in packages] ==
          ["douyin", "shipinhao", "kuaishou"])
by = {x["platform"]: x for x in packages}
C = ("platform", "video_file", "auto_publish", "title", "topics", "cover")
check("每份发布单 4.0 C 六字段齐全", all(all(k in x for k in C) for x in packages))
sph = by.get("shipinhao", {})
check("视频号 C.platform=shipinhao", sph.get("platform") == "shipinhao")
check("视频号 upload_url = 视频号助手真实发表页",
      sph.get("upload_url") == "https://channels.weixin.qq.com/platform/post/create")
check("视频号 connected=True（真发通道已接通）", sph.get("connected") is True)
check("视频号 C.title 中文无乱码",
      sph.get("title") == "小吃店爆单秘诀竟不是秘方", str(sph.get("title")))
check("视频号 C.video_file 中文路径无乱码",
      sph.get("video_file", "").endswith("成片.mp4"), str(sph.get("video_file")))
check("视频号 C.topics 去 # 落库（3 个）",
      sph.get("topics") == ["餐饮", "创业", "标准化"], str(sph.get("topics")))
check("视频号 C.auto_publish 如实（false=发布单）",
      sph.get("auto_publish") is False)
check("抖音 connected=True", by.get("douyin", {}).get("connected") is True)
check("未接通平台快手 connected=false（不伪造）",
      by.get("kuaishou", {}).get("connected") is False)
check("发布单 JSON 物理落盘且可解析",
      pkg_path.is_file() and
      json.loads(pkg_path.read_text(encoding="utf-8")).get("schema", "").startswith("4.0"))
check("by_platform 摘要逐平台回显（3 行）",
      len(out.get("by_platform") or []) == 3)
check("dry_run 全部 published=false（红线）",
      all(x.get("published") is False for x in out.get("by_platform", [])))

# 单平台（4.0 默认抖音 1 行）回归：不因参数化破坏默认行为
p2 = subprocess.run(
    [str(PY), str(WORKER), "--payload", json.dumps(
        {"video": str(clip), "title": "默认单行", "topics": [],
         "platforms": [], "dry_run": True,
         "package_path": str(tmp / "single.json")}, ensure_ascii=False)],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
    timeout=60, env=env)
l2 = [l for l in (p2.stdout or "").strip().splitlines()
      if l.strip().startswith("{") and l.strip().endswith("}")]
o2 = json.loads(l2[-1]) if l2 else {}
check("无勾选回落 4.0 默认抖音 1 行（回归）",
      [x["platform"] for x in (o2.get("package") or {}).get("packages", [])] ==
      ["douyin"])

# ---------------------------------------------------------------- B. HTTP 数据闭环
st, health = req("GET", "/api/health")
check("隔离实例就绪 /api/health 200", st == 200, str(health)[:120])

st, proj = req("POST", "/api/projects", {
    "title": "视频号发布闭环演练", "source_text": "小吃店爆单靠标准化出餐。",
    "video_type": "老板口播",
    "meta": json.dumps({"platforms": [
        {"id": "douyin", "name": "抖音"},
        {"id": "shipinhao", "name": "视频号"},
        {"id": "kuaishou", "name": "快手"}],
        "auto_publish": False}, ensure_ascii=False),
})
check("POST /api/projects（meta 双平台）200", st == 200, str(proj)[:160])
PID = proj.get("id") if isinstance(proj, dict) else ""
check("项目返回 id", bool(PID))

st, run = req("POST", "/api/jobs", {
    "project_id": PID, "mode": "example", "step_ms": 20})
check("POST /api/jobs（8-stage example）200", st == 200, str(run)[:160])

# 等 publisher stage 完成（example 每 stage ~20ms，8 stage 很快）
import time
last = ""
for _ in range(40):
    st, jobs = req("GET", f"/api/jobs?project_id={PID}")
    items = jobs.get("items", []) if isinstance(jobs, dict) else []
    if items:
        pubs = [j for j in items if j.get("stage") == "publisher"]
        if pubs and pubs[0].get("state") == "succeeded":
            last = json.dumps(pubs[0], ensure_ascii=False)
            break
    time.sleep(0.3)
check("publisher stage succeeded（数据闭环旁路已触发）", bool(last), last[:200])

st, plist = req("GET", "/api/publish-metrics/list")
check("GET /api/publish-metrics/list 200", st == 200, str(plist)[:120])

# 直接读隔离实例的 publishes 表（只读，不写）
db_path = os.environ.get("ADR0042_DB", "")
if db_path and Path(db_path).is_file():
    import sqlite3
    c = sqlite3.connect(db_path)
    c.row_factory = sqlite3.Row
    rows = [dict(r) for r in c.execute(
        "SELECT platform,status,error FROM publishes WHERE project_id=? ORDER BY rowid",
        (PID,))]
    c.close()
    stmap = {r["platform"]: r["status"] for r in rows}
    check("publishes 逐平台落库 3 行（不合并）", len(rows) == 3, str(stmap))
    check("抖音 → package", stmap.get("douyin") == "package", str(stmap))
    check("视频号 → package（不再 not_open）",
          stmap.get("shipinhao") == "package", str(stmap))
    check("快手 → not_open（未接通如实标注）",
          stmap.get("kuaishou") == "not_open", str(stmap))
    sph_err = next((r["error"] for r in rows if r["platform"] == "shipinhao"), "") or ""
    check("视频号行无「暂未开放」错误文案", "暂未开放" not in sph_err, sph_err)
else:
    check("publishes 表可查（提供 ADR0042_DB）", False, "未指定隔离库路径")

print("\n".join(results))
print(f"\n===== ADR-0042 运行态实机：{PASS} PASS / {FAIL} FAIL =====")
sys.exit(1 if FAIL else 0)
