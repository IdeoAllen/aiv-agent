"""全链路实测：8 环节真实闭环（ADR-0008/0013）· 打真实 18770 服务 + 兼容引擎增强引擎。

前提：18770 服务在跑（AIV_PORT=18770），兼容引擎服务（兼容引擎 35005）在线。
流程：
  Run A：POST /api/jobs from_stage=asr → ASR 走 4.0 引擎；
         rewrite/title 走本机 LLM（ADR-0013 本地优先，无需任何云 Key）
  Run B：仅当 Run A 未跑满 8 stage 时才 PATCH 手填文案 + POST from_stage=tts。
         ADR-0013 后 Run A 通常已 8/8 succeeded，此时再提交会新建一批
         queued job，因缓存幂等成为孤儿，_wait 会空等到超时（第 13 轮踩到）。
用法：python scripts/try_full_pipeline.py
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 默认打在线 18770；离线验收用 AIV_E2E_BASE 指向隔离实例，脚本本体不变
BASE = os.environ.get("AIV_E2E_BASE", "http://127.0.0.1:18770").rstrip("/")
REPORT_LABEL = os.environ.get("AIV_E2E_LABEL", "online")
REPORT_PATH = ROOT / "data" / f"e2e_report_{REPORT_LABEL}.json"
AUDIO = ROOT / "app" / "static_media" / "voice_samples" / "成哥音频.m4a"
REWRITTEN = ("家人们在南京开小吃店十年\n每天五点起床熬汤\n就为了一碗招牌辣汤\n"
             "有没有人和我一样\n是为了生活为了家人\n更是为了一份责任")
TITLES = ["南京小吃店老板的一天", "十年只为一碗招牌辣汤"]
TOPICS = ["南京美食", "小吃店创业", "老板日常", "本地生活", "实体店获客"]
TIMEOUT_S = 900


def http(method: str, path: str, body=None, timeout=60, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
            return r.status, (payload if raw else json.loads(payload.decode()))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def main() -> int:
    fails = []

    def check(name, cond, detail=""):
        print(f"[{'ok ' if cond else 'FAIL'}] {name}" + (f"  → {detail}" if detail else ""))
        if not cond:
            fails.append(name)

    # 1. 建项目
    st, proj = http("POST", "/api/projects", {
        "title": "闭环实测-4.0复用", "source_text": "", "video_type": "老板口播"})
    pid = proj.get("id")
    check("创建项目", st == 200 and bool(pid))
    print("  project:", pid)

    # 2. 传真实口播音频
    b64 = base64.b64encode(AUDIO.read_bytes()).decode()
    st, imp = http("POST", "/api/media/import", {
        "name": AUDIO.name, "data_b64": b64, "group": "voice_samples"})
    item = imp.get("item") or {}
    rel = "assets/" + item.get("file", "") if item.get("file") else None
    check("上传音频", st == 200 and bool(rel), str(rel))

    # 3. PATCH 项目字段（avatar_id 过 avatar preflight；4.0 引擎用默认形象）
    st, _ = http("PATCH", f"/api/projects/{pid}", {
        "source_audio": rel, "voice_id": "voice:voices:专业播音男1.mp3",
        "avatar_id": "avatar:站立测试数字人",
        "rewritten_text": REWRITTEN,
        "titles_json": json.dumps(TITLES, ensure_ascii=False),
        "topics_json": json.dumps(TOPICS, ensure_ascii=False)})
    check("PATCH 项目", st == 200)

    # 4. Run A：asr 起（4.0 ASR；rewrite/title 走本机 LLM，无 Key 也应成功）
    st, jr = http("POST", "/api/jobs", {"project_id": pid, "mode": "normal",
                                        "from_stage": "asr"})
    check("提交 Run A", st == 200, str(jr)[:120])
    _wait(pid, timeout=600)
    st, p = http("GET", f"/api/projects/{pid}")
    check("ASR 真实文本回填", bool(p.get("source_text")), (p.get("source_text") or "")[:40])
    check("SRT URL 回填", bool(p.get("srt_url")), p.get("srt_url") or "")
    st, srt = http("GET", p.get("srt_url") or "/api/health", raw=True)
    check("SRT 内容含时间轴", b" --> " in (srt or b""), str(len(srt or b"")) + "B")

    # 4b. ADR-0013：本地 LLM 改写无需 Key 即成功（不依赖云、不伪成功）
    st, jobs_a = http("GET", f"/api/jobs?project_id={pid}")
    rw = next((j for j in (jobs_a.get("items") or []) if j.get("stage") == "rewrite"), {})
    check("本地 LLM 改写无需 Key 即成功", rw.get("state") == "succeeded",
          str(rw.get("error_code") or "-"))

    # 5. Run B：仅当 Run A 未跑满 8 stage 时才需要二次提交（无本地 LLM 的旧场景）
    st, jobs_pre = http("GET", f"/api/jobs?project_id={pid}")
    succeeded = {j.get("stage") for j in (jobs_pre.get("items") or [])
                 if j.get("state") == "succeeded"}
    all_stages = {"asr", "rewrite", "title", "tts", "avatar",
                  "editor", "cover", "publisher"}
    if all_stages.issubset(succeeded):
        print("  Run A 已 8/8 succeeded，跳过 Run B 二次提交（避免 queued 孤儿）")
    else:
        st, _ = http("PATCH", f"/api/projects/{pid}", {
            "rewritten_text": REWRITTEN,
            "titles_json": json.dumps(TITLES, ensure_ascii=False),
            "topics_json": json.dumps(TOPICS, ensure_ascii=False)})
        st, jr = http("POST", "/api/jobs", {"project_id": pid, "mode": "normal",
                                            "from_stage": "tts"})
        check("提交 Run B", st == 200, str(jr)[:120])
        t0 = time.time()
        done = _wait(pid, timeout=TIMEOUT_S)
        check("Run B 收敛", done, f"{round(time.time() - t0, 1)}s")
    st, p = http("GET", f"/api/projects/{pid}")
    check("配音 URL 回填", bool(p.get("audio_url")), p.get("audio_url") or "")
    check("成片 URL 回填", bool(p.get("video_url")), p.get("video_url") or "")
    check("封面 URL 回填", bool(p.get("cover_url")), p.get("cover_url") or "")
    check("发布状态回填", bool(p.get("publish_json")), (p.get("publish_json") or "")[:80])

    st, wav = http("GET", p.get("audio_url") or "/api/health", raw=True, timeout=60)
    check("配音可下载", st == 200 and len(wav or b"") > 50000, str(len(wav or b"")) + "B")
    st, mp4 = http("GET", p.get("video_url") or "/api/health", raw=True, timeout=120)
    check("成片可下载", st == 200 and len(mp4 or b"") > 100000, str(len(mp4 or b"")) + "B")
    st, png = http("GET", p.get("cover_url") or "/api/health", raw=True, timeout=60)
    check("封面可下载", st == 200 and len(png or b"") > 20000, str(len(png or b"")) + "B")

    # 6. 逐 stage 引擎标注 + 结构化报告落盘（在线/离线对照用）
    st, jobs = http("GET", f"/api/jobs?project_id={pid}")
    stage_rows = []

    def _result_obj(j):
        v = j.get("result_json")
        if isinstance(v, dict):
            return v
        try:
            return json.loads(v or "{}")
        except Exception:
            return {}

    for j in (jobs.get("items") or []):
        if j.get("state") not in ("succeeded", "failed"):
            continue
        res = _result_obj(j)
        payload = res.get("payload") if isinstance(res, dict) else {}
        if not isinstance(payload, dict):
            payload = {}
        row = {"stage": j.get("stage"), "state": j.get("state"),
               "error_code": j.get("error_code"),
               "engine": payload.get("engine"),
               "engine_source": payload.get("engine_source"),
               "degraded": payload.get("degraded"),
               "degraded_reason": payload.get("degraded_reason"),
               "srt_status": payload.get("srt_status"),
               "subtitle_template": payload.get("subtitle_template")}
        stage_rows.append(row)
        print(f"  stage={row['stage']:<10} state={row['state']:<10}"
              f" src={row['engine_source'] or '-':<12}"
              f" degraded={row['degraded']} err={row['error_code'] or '-'}")
    pj = json.loads(p.get("publish_json") or "{}")
    check("发布包就绪（非弹窗模式）", pj.get("dry_run") is True, str(pj)[:100])

    report = {"label": REPORT_LABEL, "base": BASE, "project_id": pid,
              "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
              "checks_failed": fails, "all_ok": not fails,
              "artifact_urls": {"audio": p.get("audio_url"),
                                "video": p.get("video_url"),
                                "cover": p.get("cover_url"),
                                "srt": p.get("srt_url")},
              "publish": pj, "stages": stage_rows}
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    print(f"  报告: {REPORT_PATH}")

    print()
    print("FAILED:" if fails else "ALL OK", fails or "")
    return 1 if fails else 0


def _wait(pid: str, timeout: int) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        _, jobs = http("GET", f"/api/jobs?project_id={pid}")
        items = jobs.get("items") or []
        active = [j for j in items if j.get("state") in ("queued", "generating")]
        if not active and items:
            return True
        time.sleep(3)
    return False


if __name__ == "__main__":
    sys.exit(main())
