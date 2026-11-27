"""端到端实测：五步向导真实 normal 链路（ADR-0007）。

复现前端调用序列（一次性临时实例，跑完自动退出，不碰 :8765 / 不污染 data/）：
  1. POST /api/projects                     创建项目
  2. POST /api/media/import (base64)        上传真实口播音频（复用素材中心）
  3. PATCH /api/projects/{pid}              保存 source_audio
  4. POST /api/jobs (mode=normal)           触发八步流水线
  5. 轮询 /api/jobs                         等八步终态
  6. 校验：ASR 真识别 / TTS 真合成 / 其余六步明确示意 / 产物 URL 可访问 / 字段回填

用法：python scripts/try_real_pipeline.py
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 必须在 import app 之前设置，确保全链路落在隔离目录
_TMP = tempfile.mkdtemp(prefix="aiv-real-pipeline-")
os.environ["AIV_DATA_DIR"] = _TMP

import uvicorn  # noqa: E402
from app import config  # noqa: E402
from app.main import app  # noqa: E402

PORT = int(os.environ.get("AIV_REAL_PORT", "18769"))
BASE = f"http://127.0.0.1:{PORT}"
AUDIO = ROOT / "app" / "static_media" / "voice_samples" / "成哥音频.m4a"
FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'ok ' if cond else 'FAIL'}] {name}" + (f"  → {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def http(method: str, path: str, body=None, timeout=30, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
            return r.status, (payload if raw else json.loads(payload.decode()))
    except urllib.error.HTTPError as e:
        body_b = e.read()
        try:
            return e.code, json.loads(body_b.decode() or "{}")
        except Exception:
            return e.code, body_b


def main() -> None:
    # 示意素材（未接真实模型的六个环节需要）
    dst = Path(_TMP) / "examples" / "sample_assets"
    dst.mkdir(parents=True, exist_ok=True)
    src = ROOT / "data" / "examples" / "sample_assets"
    for f in src.glob("*"):
        shutil.copy2(f, dst / f.name)

    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=PORT, log_level="error", access_log=False))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(60):
        try:
            http("GET", "/api/health")
            break
        except Exception:
            time.sleep(0.2)

    print("== 五步向导真实 normal 链路 ==")
    s, h = http("GET", "/api/health")
    check("health", s == 200 and h.get("ok") is True)

    # 1. 创建项目
    s, p = http("POST", "/api/projects", {"title": "真实链路实测"})
    check("创建项目", s == 200 and bool(p.get("id")), str(p)[:100])
    pid = p["id"]

    # 2. 上传真实口播音频（复用素材中心，不重复造轮子）
    b64 = base64.b64encode(AUDIO.read_bytes()).decode()
    s, im = http("POST", "/api/media/import",
                 {"name": AUDIO.name, "data_b64": b64, "group": "uploads"})
    check("上传真实音频", s == 200 and bool(im.get("item", {}).get("rel")), str(im)[:120])
    rel = im["item"]["rel"]

    # 3. 保存 source_audio（PATCH 只更新提交字段，不清空其它列）
    s, pp = http("PATCH", f"/api/projects/{pid}", {"source_audio": rel})
    check("保存音频到项目", s == 200 and pp.get("source_audio") == rel,
          str(pp.get("source_audio")))

    # 4. 触发八步流水线
    t0 = time.time()
    s, r = http("POST", "/api/jobs", {"project_id": pid, "mode": "normal"})
    check("提交 normal 任务", s == 200 and r.get("ok") is True, str(r)[:120])

    # 5. 轮询终态（ASR ~5s + TTS ~2s，给足 120s）
    states: dict[str, str] = {}
    deadline = time.time() + 120
    while time.time() < deadline:
        s, js = http("GET", f"/api/jobs?project_id={pid}")
        items = js.get("items", [])
        if items and all(i["state"] in ("succeeded", "failed") for i in items):
            states = {i["stage"]: i["state"] for i in items}
            break
        time.sleep(0.5)
    elapsed = round(time.time() - t0, 1)
    check("八步全部 succeeded", len(states) == 8
          and all(v == "succeeded" for v in states.values()), f"{elapsed}s {states}")

    # 6. 逐项校验
    s, proj = http("GET", f"/api/projects/{pid}")
    text = proj.get("source_text") or ""
    check("ASR 真实文本回填", "狂赚270万美元" in text and "示意" not in text,
          text[:60])

    s, srt = http("GET", proj.get("srt_url") or "/none", raw=True)
    check("真实 SRT 可访问", s == 200 and b"-->" in srt,
          f"HTTP {s}, {len(srt)}B")

    s, wav = http("GET", proj.get("audio_url") or "/none", raw=True)
    check("真实 TTS wav 可访问", s == 200 and len(wav) > 100_000,
          f"HTTP {s}, {len(wav)}B")

    by_stage = {}
    s, js = http("GET", f"/api/jobs?project_id={pid}")
    for i in js.get("items", []):
        if i.get("result_json"):
            by_stage[i["stage"]] = json.loads(i["result_json"])

    for stage in ("asr", "tts"):
        d = by_stage.get(stage, {})
        md, pl = d.get("metadata", {}), d.get("payload", {})
        check(f"{stage} 为真实产物", md.get("real") is True
              and pl.get("placeholder") is False,
              str(pl.get("engine", ""))[:60])
    for stage in ("rewrite", "title", "avatar", "editor", "cover", "publisher"):
        d = by_stage.get(stage, {})
        check(f"{stage} 明确标注示意", d.get("metadata", {}).get("placeholder") is True
              and d.get("payload", {}).get("placeholder") is True)

    server.should_exit = True
    t.join(timeout=5)
    print("\n" + "=" * 52)
    print(f"耗时 {elapsed}s · 成本 ¥0（本机离线 ASR + 免费 edge-tts）")
    print(f"数据目录 {_TMP}")
    if FAILS:
        print(f"FAILED: {len(FAILS)} -> {FAILS}")
        sys.exit(1)
    print("PASSED")


if __name__ == "__main__":
    main()
