"""本地自足链路 PoC（ADR-0013 Phase 1）· 只读盘点 + 本机 LLM 真跑验证。

用法：
  python scripts/poc_local_stack.py                     盘点 + 若 Ollama 在线则真跑一次本地改写
  python scripts/poc_local_stack.py --no-llm           只盘点，不调用模型
  python scripts/poc_local_stack.py --text "原文案"     指定改写输入

约束：
- 不下载任何权重、不写产品数据库、不修改任何现有产物；
- 仅把报告写到 data/poc_local_report.json；
- 不启动任何服务（Ollama / 4.0 不在线时只报告状态，由调用方决定是否拉起）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OLLAMA = os.environ.get("AIV_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
M40 = os.environ.get("AIV_METAHUMAN_URL", "http://127.0.0.1:35005").rstrip("/")
HOME = Path.home()
HF_HUB = HOME / ".cache" / "huggingface" / "hub"
OLLAMA_MANIFESTS = HOME / ".ollama" / "models" / "manifests"
REPORT = ROOT / "data" / "poc_local_report.json"

DEFAULT_TEXT = (
    "大家好，今天给大家讲一下我们这个产品到底能帮你做什么。"
    "其实很简单，你把一段录音丢进来，它就能自动出文案、自动配音、"
    "自动剪成一条能发的短视频，全程不用你自己动手。"
)


def _get(url: str, timeout: float = 3.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def _post(url: str, payload: dict, timeout: float = 240.0):
    req = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _dirs(path: Path, limit: int = 20) -> list[str]:
    if not path.is_dir():
        return []
    return sorted(p.name for p in path.iterdir() if p.is_dir())[:limit]


def probe() -> dict:
    rep: dict = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "checks": {}, "assets": {}}

    # --- 兼容引擎增强引擎（可选增强，不再是前提） ---
    alg = _get(M40 + "/algorithm/status/", timeout=3) or {}
    d = alg.get("data") or {}
    rep["checks"]["m40_online"] = bool(alg)
    rep["checks"]["m40_tts"] = d.get("v2_voice_status")
    rep["checks"]["m40_avatar"] = d.get("video_sync_status")

    # --- Ollama 本机 LLM ---
    tags = _get(OLLAMA + "/api/tags", timeout=3)
    models = [m.get("name", "") for m in (tags or {}).get("models", [])]
    rep["checks"]["ollama_online"] = tags is not None
    rep["assets"]["ollama_models"] = models
    rep["assets"]["ollama_manifests"] = (
        [str(p.relative_to(OLLAMA_MANIFESTS)).replace("\\", "/")
         for p in OLLAMA_MANIFESTS.rglob("*") if p.is_file()]
        if OLLAMA_MANIFESTS.is_dir() else [])

    # --- HF 缓存（ASR / 唇形同步 / 声码器） ---
    rep["assets"]["hf_hub_models"] = _dirs(HF_HUB, 30)

    # --- 工具链 ---
    rep["checks"]["ffmpeg"] = shutil.which("ffmpeg") or ""
    rep["checks"]["python"] = sys.executable
    for name in ("faster_whisper", "edge_tts", "PIL", "onnxruntime", "llama_cpp"):
        try:
            __import__(name)
            rep["checks"]["py_" + name] = True
        except Exception:
            rep["checks"]["py_" + name] = False

    # --- 本机数字人 / 素材资产 ---
    for label, p in (("echomimic", Path("D:/AI/EchoMimic")),
                     ("comfyui", Path("D:/AI/ComfyUI")),
                     ("static_media", ROOT / "app" / "static_media")):
        rep["assets"][label] = _dirs(p, 20) if p.is_dir() else []
    voices = ROOT / "app" / "static_media" / "voices"
    rep["assets"]["voice_files"] = (
        [p.name for p in voices.iterdir() if p.is_file()][:20]
        if voices.is_dir() else [])
    return rep


def _load_system_prompt() -> str:
    """读 4.0 prompt1（rewrite.md 的 System 段），验证真实提示词而非自造。"""
    f = ROOT / "adapters" / "contracts" / "prompts" / "rewrite.md"
    if not f.is_file():
        return "你是短视频文案改写助手。把口播稿改成一段适合抖音的纯净文案，只用逗号和句号，200字以内。"
    lines, buf, cur = f.read_text(encoding="utf-8").splitlines(), [], None
    for line in lines:
        if line.strip() == "## System":
            cur, buf = "sys", []
            continue
        if line.strip() == "## User":
            break
        if cur is None and line.startswith("#") and not line.startswith("##"):
            continue
        if cur == "sys":
            buf.append(line)
    return "\n".join(buf).strip()


def _clean(raw: str) -> str:
    t = re.sub(r"^```[a-zA-Z]*\s*", "", (raw or "").strip())
    t = re.sub(r"\s*```$", "", t)
    out = []
    for line in t.splitlines():
        s = line.strip()
        if not s:
            continue
        s = re.sub(r"^\d+\s*[\.、\)）]\s*", "", s)
        s = re.sub(r"^(?:改写(?:后)?(?:的)?文案|输出|结果|正文)\s*[:：]\s*", "", s)
        s = s.strip("'\"“”‘’`")
        if s.startswith("【") or s.startswith("#"):
            continue
        s = re.sub(r"[？?！!；;：:、]", "，", s)
        out.append(s)
    t = "".join(out) if out else t
    t = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9，。]", "", t)
    t = re.sub(r"[，]{2,}", "，", t)
    return t.strip(" \n，")


def run_local_llm(rep: dict, text: str) -> None:
    models = rep["assets"].get("ollama_models") or []
    if not models:
        rep["llm"] = {"ok": False, "reason": "Ollama 未在线或无模型"}
        return
    model = next((m for m in models if "qwen" in m.lower()), models[0])
    system = _load_system_prompt()
    user = f"人设：通用短视频博主，口语化、有网感\n原始文案：{text}"
    payload = {"model": model, "stream": False,
               "messages": [{"role": "system", "content": system},
                            {"role": "user", "content": user}],
               "options": {"temperature": 0.7, "num_predict": 400}}
    t0 = time.time()
    try:
        r = _post(OLLAMA + "/api/chat", payload, timeout=300)
        raw = ((r.get("message") or {}).get("content") or "").strip()
        final = _clean(raw)
        elapsed = round(time.time() - t0, 1)
        rep["llm"] = {
            "ok": bool(final), "model": model, "elapsed_sec": elapsed,
            "raw_chars": len(raw), "clean_chars": len(final),
            "single_paragraph": ("\n" not in final),
            "within_200": len(final) <= 200,
            "prompt_chars": len(system),
            "clean_text": final[:300],
            "raw_preview": raw[:300],
        }
    except Exception as e:
        rep["llm"] = {"ok": False, "model": model,
                      "elapsed_sec": round(time.time() - t0, 1),
                      "reason": f"{type(e).__name__}: {e}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--text", default=DEFAULT_TEXT)
    args = ap.parse_args()

    rep = probe()
    if not args.no_llm:
        if rep["checks"]["ollama_online"]:
            run_local_llm(rep, args.text)
        else:
            rep["llm"] = {"ok": False, "reason": "Ollama 未在线（本脚本不自动拉起服务）"}
    rep["ready"] = {
        "asr_local": any("faster-whisper" in m for m in rep["assets"]["hf_hub_models"]),
        "llm_local": bool((rep.get("llm") or {}).get("ok")),
        "ffmpeg": bool(rep["checks"]["ffmpeg"]),
        "m40_optional": rep["checks"]["m40_online"],
        "lipsync_asset": any("MuseTalk" in m for m in rep["assets"]["hf_hub_models"]),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    c, a, l = rep["checks"], rep["assets"], rep.get("llm") or {}
    print("=== 本地自足链路 PoC (ADR-0013 Phase 1) ===")
    print(f"[{'OK' if c['m40_online'] else '--'}] 4.0 引擎(可选增强)  tts={c['m40_tts']} avatar={c['m40_avatar']}")
    print(f"[{'OK' if c['ollama_online'] else '--'}] Ollama 本机 LLM    models={a['ollama_models']}")
    print(f"[{'OK' if a['hf_hub_models'] else '--'}] HF 缓存            {len(a['hf_hub_models'])} 个模型")
    print(f"[{'OK' if c['ffmpeg'] else '--'}] ffmpeg              {c['ffmpeg'] or '未找到'}")
    print(f"[{'OK' if l.get('ok') else '--'}] 本地改写真跑         "
          f"model={l.get('model','-')} {l.get('elapsed_sec','-')}s "
          f"chars={l.get('clean_chars','-')} 单段={l.get('single_paragraph','-')} "
          f"<=200字={l.get('within_200','-')}")
    if l.get("clean_text"):
        print(f"    输出：{l['clean_text'][:120]}")
    if l.get("reason"):
        print(f"    原因：{l['reason']}")
    print(f"报告：{REPORT}")
    print(f"就绪度：{rep['ready']}")
    return 0 if rep["ready"]["asr_local"] and rep["ready"]["ffmpeg"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
