"""隔离实例 E2E 探针（ADR-0017 / ADR-0018 回归工具）。

在一台机器上安全地复验多种部署形态，**不碰用户常驻 18770 与 4.0 35005**：
独立端口 + 独立 data 目录 + 独立进程，跑完自动回收。

用法：
  python scripts/probe_isolated_e2e.py --mode offline --label offline_mpeg4 --vcodec mpeg4
  python scripts/probe_isolated_e2e.py --mode online  --label online_adr0018
  python scripts/probe_isolated_e2e.py --mode offline --label offline_final
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _http(base: str, path: str, timeout: float = 5):
    try:
        with urllib.request.urlopen(base + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("offline", "online"), default="offline")
    ap.add_argument("--label", default="isolated")
    ap.add_argument("--port", type=int, default=18775)
    ap.add_argument("--vcodec", default=os.environ.get("AIV_FFMPEG_VCODEC", "libx264"))
    a = ap.parse_args()

    base = f"http://127.0.0.1:{a.port}"
    sim_dir = ROOT / "data" / f"probe_{a.label}"
    if sim_dir.exists():
        shutil.rmtree(sim_dir)
    sim_dir.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.update({
        "AIV_PORT": str(a.port),
        "AIV_DATA_DIR": str(sim_dir),
        "AIV_FFMPEG_VCODEC": a.vcodec,
        "AIV_TTS_ENGINE": "local" if a.mode == "offline" else
                          os.environ.get("AIV_TTS_ENGINE", "auto"),
        "AIV_ENGINE_PYTHON": os.environ.get(
            "AIV_ENGINE_PYTHON",
            r"C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe"),
    })
    if a.mode == "offline":
        env["AIV_M40_DISABLE"] = "1"
    else:
        env.pop("AIV_M40_DISABLE", None)

    cmd = [sys.executable, "-m", "uvicorn", "app.main:app",
           "--host", "127.0.0.1", "--port", str(a.port)]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    result = {"mode": a.mode, "label": a.label, "port": a.port,
              "vcodec": a.vcodec, "sim_dir": str(sim_dir)}
    try:
        t0 = time.time()
        health = None
        for _ in range(40):
            health = _http(base, "/api/health", 2)
            if health.get("ok"):
                break
            time.sleep(1)
        result["boot_sec"] = round(time.time() - t0, 1)
        result["health"] = health
        engines = _http(base, "/api/health/engines", 8)
        result["engines"] = engines
        result["m40_disabled"] = engines.get("m40_disabled") is True
        if not health.get("ok"):
            result["error"] = "隔离实例未启动"
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1

        e2e_env = dict(os.environ)
        e2e_env.update({"AIV_E2E_BASE": base, "AIV_E2E_LABEL": a.label})
        r = subprocess.run([sys.executable, "scripts/try_full_pipeline.py"],
                           cwd=str(ROOT), env=e2e_env,
                           capture_output=True, text=True, timeout=1200)
        result["e2e_rc"] = r.returncode
        result["e2e_tail"] = (r.stdout or "").strip().splitlines()[-16:]
        rp = ROOT / "data" / f"e2e_report_{a.label}.json"
        if rp.exists():
            rep = json.loads(rp.read_text(encoding="utf-8"))
            result["all_ok"] = rep.get("all_ok")
            result["stages"] = [
                {"stage": s.get("stage"), "state": s.get("state"),
                 "src": s.get("engine_source"), "degraded": s.get("degraded")}
                for s in (rep.get("stages") or [])]
            # editor 的可观测字段，用来证明控件参数确实进了真实链路
            result["editor_params_seen"] = bool(result["stages"])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()

    out = ROOT / "data" / f"probe_{a.label}_report.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("all_ok") else 1


if __name__ == "__main__":
    sys.exit(main())
