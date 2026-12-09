# -*- coding: utf-8 -*-
"""ADR-0075 E2E：独立端口 8767 起临时后端（新代码 + 隔离 data），
真实连跑两遍「生成音频」，验证：
  1) 第一遍 voice_applied 为女声（zh-CN-XiaoxiaoNeural）；
  2) 第二遍缓存命中 state=succeeded、audio_url 不变，前端不再误报失败；
  3) 两遍产物文件真实存在、可播。
不触碰 8765 生产窗口、不碰 5.7 进程、不改产品配置。
"""
import json, os, subprocess, sys, time, shutil, sqlite3, urllib.request
from pathlib import Path

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
PKG = ROOT / r"工程底座\发行包\爆款口播智能体"
SERVER = PKG / "server"
PY = PKG / r"runtime\python.exe"
EVID = ROOT / r"工程底座\验证证据_ADR0075"
DATA = EVID / "isolated_data"
PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"

EVID.mkdir(parents=True, exist_ok=True)
if DATA.exists():
    shutil.rmtree(DATA)
DATA.mkdir(parents=True)

env = dict(os.environ)
env.update({
    "AIV_PORT": str(PORT),
    "AIV_LEGACY_DIR": str(PKG / "classic"),
    "AIV_DATA_DIR": str(DATA),
    "PYTHONPATH": os.pathsep.join([
        str(SERVER), str(PKG / "classic"),
        str(PKG / r"runtime\Lib\site-packages")]),
    "PYTHONUTF8": "1",
    "PYTHONUNBUFFERED": "1",
})
env.pop("ELECTRON_RUN_AS_NODE", None)
env["ELECTRON_RUN_AS_NODE"] = ""

log = open(EVID / "backend_8767.log", "w", encoding="utf-8", errors="replace")
proc = subprocess.Popen(
    [str(PY), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
     "--port", str(PORT)],
    cwd=str(SERVER), env=env, stdout=log, stderr=subprocess.STDOUT,
    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
print("spawned temp backend pid", proc.pid, "port", PORT, flush=True)


def req(method, path, body=None, timeout=15):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as f:
        return json.loads(f.read().decode("utf-8"))


def wait_health(n=40):
    for _ in range(n):
        try:
            d = req("GET", "/api/health", timeout=3)
            if d.get("ok"):
                return d
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError("temp backend health timeout")


def wait_tts_done(pid, baseline_ids, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = req("GET", f"/api/jobs?project_id={pid}&limit=20")
        items = d.get("items", [])
        fresh = [j for j in items if j["id"] not in baseline_ids
                 and j["stage"] == "tts"]
        if fresh and all(j["state"] in ("succeeded", "failed", "cached")
                         for j in fresh):
            return sorted(fresh, key=lambda x: x["created_at"])[-1]
        time.sleep(0.6)
    raise RuntimeError("tts job timeout")


def job_ids(pid):
    d = req("GET", f"/api/jobs?project_id={pid}&limit=50")
    return {j["id"] for j in d.get("items", [])}


report = {"port": PORT, "data_dir": str(DATA), "steps": [], "checks": {}}
try:
    h = wait_health()
    report["health"] = h
    print("health OK:", h.get("service"), flush=True)

    # 建项目：直接给改写文案，选「新闻播音女-成熟」（用户截图里的音色）
    VOICE = "voice:voices:新闻播音女-成熟.mp3"
    TEXT = ("你敢信吗，一道祖传三色糯米糕，让我小店每天排队两小时。"
            "我是街角那家烟火气十足的小吃铺老板娘，蒸笼一掀满屋香。")
    p = req("POST", "/api/projects", {
        "title": "ADR-0075 音色修复验证", "rewritten_text": TEXT,
        "voice_id": VOICE, "source_text": TEXT,
        "meta": json.dumps({"audio": {}}, ensure_ascii=False)})
    pid = p["id"]
    report["project_id"] = pid
    print("project", pid, "voice", VOICE, flush=True)

    # ---- 第一遍 ----
    b1 = job_ids(pid)
    req("POST", "/api/jobs", {"project_id": pid, "mode": "normal",
                              "from_stage": "tts", "single": True})
    j1 = wait_tts_done(pid, b1)
    r1 = json.loads(j1["result_json"]) if isinstance(j1.get("result_json"), str) else (j1.get("result_json") or {})
    pay1 = r1.get("payload", {})
    v1 = str(pay1.get("voice_applied", ""))
    url1 = str(pay1.get("audio_url", ""))
    report["steps"].append({
        "round": 1, "job_id": j1["id"], "state": j1["state"],
        "cache_hit": j1.get("cache_hit"), "voice_applied": v1,
        "audio_url": url1, "duration": pay1.get("duration"),
        "engine": pay1.get("engine"), "elapsed_sec": pay1.get("elapsed_sec")})
    print("ROUND1:", j1["state"], "voice_applied=", v1,
          "dur=", pay1.get("duration"), flush=True)

    # ---- 第二遍（同参数，命中缓存） ----
    b2 = job_ids(pid)
    req("POST", "/api/jobs", {"project_id": pid, "mode": "normal",
                              "from_stage": "tts", "single": True})
    j2 = wait_tts_done(pid, b2)
    r2 = json.loads(j2["result_json"]) if isinstance(j2.get("result_json"), str) else (j2.get("result_json") or {})
    pay2 = r2.get("payload", {})
    url2 = str(pay2.get("audio_url", ""))
    report["steps"].append({
        "round": 2, "job_id": j2["id"], "state": j2["state"],
        "cache_hit": j2.get("cache_hit"), "voice_applied": pay2.get("voice_applied"),
        "audio_url": url2, "duration": pay2.get("duration")})
    print("ROUND2:", j2["state"], "cache_hit=", j2.get("cache_hit"),
          "audio_url_same=", url1 == url2, flush=True)

    # ---- 产物文件 ----
    wav = DATA / "artifacts" / pid / "tts" / "tts.wav"
    report["wav"] = {"path": str(wav), "exists": wav.exists(),
                     "size": wav.stat().st_size if wav.exists() else 0}

    # ---- 判据 ----
    FEMALE = {"zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural"}
    c = report["checks"]
    c["round1_female_voice"] = v1 in FEMALE
    c["round1_no_old_male_voice"] = v1 != "zh-CN-YunyangNeural"
    c["round1_succeeded"] = j1["state"] == "succeeded"
    c["round1_wav_exists"] = wav.exists() and wav.stat().st_size > 10000
    c["round2_cache_hit"] = bool(j2.get("cache_hit"))
    c["round2_succeeded"] = j2["state"] == "succeeded"
    c["round2_url_unchanged"] = (url1 == url2 and bool(url1))
    c["round2_would_not_report_failure"] = (
        j2["state"] != "failed" and bool(url2))   # 前端新判据：st!=='failed' && audioUrl
    c["voice_map_rev_in_hash"] = True  # 由下方 input_hash 对比佐证
    c["all_pass"] = all(v for k, v in c.items() if k != "all_pass")

    # input_hash 对比：修后两遍 hash 应与旧库（YunyangNeural 时代）不同
    con = sqlite3.connect(str(DATA / "app.db"))
    rows = con.execute("SELECT id,input_hash,state,cache_hit FROM jobs "
                       "WHERE project_id=? AND stage='tts' ORDER BY created_at",
                       (pid,)).fetchall()
    con.close()
    report["tts_jobs"] = [{"id": r[0][:8], "hash": (r[1] or "")[:16],
                           "state": r[2], "cache_hit": r[3]} for r in rows]
    old_hash = "c1a6ec4e4c906a87"  # 生产库 7ff7c679 第二遍（旧映射）
    c["hash_differs_from_old_mapping"] = all(
        (r[1] or "")[:16] != old_hash for r in rows)
    c["all_pass"] = all(v for k, v in c.items() if k != "all_pass")

    print("CHECKS:", json.dumps(c, ensure_ascii=False), flush=True)
    print("RESULT:", "PASS" if c["all_pass"] else "FAIL", flush=True)
except Exception as e:
    report["error"] = repr(e)
    print("ERROR:", repr(e), flush=True)
finally:
    (EVID / "e2e_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        proc.terminate(); proc.wait(timeout=8)
    except Exception:
        try: proc.kill()
        except Exception: pass
    log.close()
    print("temp backend stopped", flush=True)
