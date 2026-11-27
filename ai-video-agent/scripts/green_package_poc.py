"""green 一体化包 PoC（ADR-0013 Phase 3 / ADR-0015）。

**不伪称「干净机器验证通过」**：本脚本做的是本机「干净环境模拟」——
独立数据目录 + 禁用 4.0 + 独立端口 + 只随包资产，验证三件事：
1. 随包资产清单是否自足（代码 / 静态 / 运行时 / 权重）
2. 在隔离环境下能否启动服务并完成 8 环节出片
3. 包体、CPU 耗时、缺失依赖三项实测值

真正「干净物理机双击即用」仍需在第二台未装 Python / 未装兼容引擎 / 无 Ollama
的机器上验证，本脚本输出该验收清单，不代替。

用法：
  python scripts/green_package_poc.py --audit       # 只盘点，不起服务
  python scripts/green_package_poc.py --simulate    # 起隔离实例并跑全链路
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

SIM_PORT = int(os.environ.get("AIV_GREEN_PORT", "18773"))
SIM_DIR = ROOT / "data" / "green_sim"
SIM_BASE = f"http://127.0.0.1:{SIM_PORT}"
# 待分发素材目录：由 scripts/build_release_media.py --out 生成，只含可随包素材
RELEASE_MEDIA = Path(os.environ.get(
    "AIV_RELEASE_MEDIA", str(ROOT / "data" / "release_media")))

# 随包资产：只列真正需要分发的，不含 data/ 下的运行产物
BUNDLE = [
    ("app", "应用代码 + 前端 dist；其中 app/static_media 发布时须用"
            " build_release_media.py --out 的净化目录替换（只带 7 项可随包素材，"
            " 37 项 unverified 不得整目录随包）"),
    ("adapters", "8 环节适配器 / 契约 / 提示词 / 规则"),
    ("license", "授权码校验"),
]
# 运行时（不随包，由客户机已有或 green 包提供）
RUNTIME = ["python>=3.10", "fastapi", "uvicorn", "Pillow",
           "faster-whisper + ctranslate2（ASR 兜底）",
           "win32com / pywin32（本机 SAPI，Windows 自带语音）",
           "ffmpeg（必须 LGPL 构建，且需提供 AIV_FFMPEG_VCODEC 对应编码器；"
           "由 scripts/release_gate.py 实测判定）"]
# 权重（本方案默认零随包权重）
WEIGHTS = [
    "LLM：默认复用客户机本地后端（Ollama / llama.cpp server / GGUF），或随包 Qwen3-0.6B Q4（Apache-2.0，~397MB）",
    "ASR：faster-whisper small（本机 HF 缓存，CPU int8 离线）",
    "TTS：操作系统自带 SAPI 中文语音（零权重）",
    "数字人：静态形象视频 + ffmpeg 合成（零权重）",
]


def _dir_size(p: Path) -> int:
    if not p.exists():
        return 0
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def _mb(n: int) -> float:
    return round(n / 1024 / 1024, 2)


def _gate_summary() -> dict:
    """调发布门禁取实时结论，不再把 ffmpeg 许可证写成硬编码的一句话。"""
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import release_gate
        # 与真实分发内容对齐：门禁检查净化后的待分发目录，而非开发素材库总量
        rep = release_gate.build_report(bundle_media=str(RELEASE_MEDIA))
        return {
            "ok": rep["ok"],
            "license_class": rep["license"]["license_class"],
            "license_confidence": rep["license"]["confidence"],
            "vcodec": rep["vcodec"],
            "vcodec_available": rep["vcodec_available"],
            "encoder_candidates": rep["encoder_candidates"],
            "blocking": rep["blocking"],
            "report": "data/release_gate_report.json",
        }
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}", "blocking": []}


def audit() -> dict:
    parts = []
    for rel, why in BUNDLE:
        p = ROOT / rel
        parts.append({"path": rel, "why": why,
                      "exists": p.exists(), "size_mb": _mb(_dir_size(p))})
    # app 已含 web_dist，避免重复计数
    total = _dir_size(ROOT / "app") + _dir_size(ROOT / "adapters") \
        + _dir_size(ROOT / "license")
    # 明确不计入的
    excluded = {d: _mb(_dir_size(ROOT / d)) for d in
                ("data", "preview", "docs", "_reference", "scripts",
                 "tests", "webapp", "_archive_canvas")}
    gate = _gate_summary()
    blocks = list(gate.get("blocking") or [])
    if gate.get("error"):
        blocks.append("发布门禁未跑通：" + gate["error"])

    # 发布包素材净化实测：包内 static_media 必须是净化目录，不能是开发素材库整目录
    try:
        import build_release_media
        media = build_release_media.verify_dir(RELEASE_MEDIA)
        media_plan = build_release_media.plan()
    except Exception as e:
        media = {"ok": False, "issues": [f"净化脚本不可用：{type(e).__name__}: {e}"]}
        media_plan = {}
    if not media.get("ok"):
        blocks.append(
            "发布包素材目录未净化：先跑 python scripts/build_release_media.py "
            "--out data/release_media，并把包内 app/static_media 替换为该目录"
            "（当前开发素材库含 37 项 unverified，不得整目录随包）")

    blocks += [
        "本机无独立 GGUF 权重、无 llama-cpp-python：随包小模型仍需发布方准备（见 scripts/prepare_portable_llm.py --plan）",
        "Ollama 为常驻服务：若不随包 GGUF，则客户机需自备本地 LLM 后端（已做成可插拔，不硬绑）",
        "干净物理机验证未做（需第二台未装 Python / 未装兼容引擎 / 无 Ollama 的机器）",
    ]
    return {
        "bundle_parts": parts,
        "code_and_assets_mb": _mb(total),
        "excluded_from_bundle_mb": excluded,
        "estimated_bundle_mb_without_weights": _mb(total),
        "estimated_bundle_mb_with_06b_gguf": round(_mb(total) + 397, 2),
        "runtime": RUNTIME,
        "weights": WEIGHTS,
        "release_gate": gate,
        "release_media": media,
        "release_media_plan": {
            "will_bundle": media_plan.get("will_bundle"),
            "will_exclude": media_plan.get("will_exclude"),
            "dir": str(RELEASE_MEDIA),
        },
        "hard_blocks": list(dict.fromkeys(blocks)),
    }


def _http(path: str, timeout: float = 5):
    try:
        with urllib.request.urlopen(SIM_BASE + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


def simulate() -> dict:
    if SIM_DIR.exists():
        shutil.rmtree(SIM_DIR)
    SIM_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "AIV_PORT": str(SIM_PORT),
        "AIV_M40_DISABLE": "1",
        "AIV_DATA_DIR": str(SIM_DIR),
        "AIV_TTS_ENGINE": "local",
        "AIV_ENGINE_PYTHON": os.environ.get(
            "AIV_ENGINE_PYTHON",
            r"C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe"),
    })
    cmd = [sys.executable, "-m", "uvicorn", "app.main:app",
           "--host", "127.0.0.1", "--port", str(SIM_PORT)]
    t0 = time.time()
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        health = None
        for _ in range(30):
            health = _http("/api/health", 2)
            if health.get("ok"):
                break
            time.sleep(1)
        boot_sec = round(time.time() - t0, 1)
        engines = _http("/api/health/engines", 8)
        result = {"boot_sec": boot_sec, "health": health,
                  "engines": engines,
                  "offline_4_0": engines.get("m40_disabled") is True}
        # 全链路出片：复用已定版 E2E 脚本，指向隔离实例
        e2e_env = dict(os.environ)
        e2e_env.update({"AIV_E2E_BASE": SIM_BASE,
                        "AIV_E2E_LABEL": "green_sim"})
        r = subprocess.run([sys.executable, "scripts/try_full_pipeline.py"],
                           cwd=str(ROOT), env=e2e_env,
                           capture_output=True, text=True, timeout=900)
        result["e2e_rc"] = r.returncode
        result["e2e_tail"] = (r.stdout or "").strip().splitlines()[-14:]
        report_path = ROOT / "data" / "e2e_report_green_sim.json"
        if report_path.exists():
            rep = json.loads(report_path.read_text(encoding="utf-8"))
            result["e2e_all_ok"] = rep.get("all_ok")
            result["stages"] = rep.get("stages")
            result["artifacts_mb"] = {
                k: _mb(_dir_size(SIM_DIR / "artifacts"))
                for k in ["产物目录"]
            }
        return result
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--gate-strict", action="store_true",
                    help="发布门禁有硬阻断时 exit 1（给打包脚本用）")
    a = ap.parse_args()
    out = audit()
    if a.simulate:
        out["simulation"] = simulate()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    (ROOT / "data" / "green_package_report.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    if a.gate_strict and not (out.get("release_gate") or {}).get("ok", False):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
