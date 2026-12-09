# -*- coding: utf-8 -*-
"""ADR-0073: local real-call probe of CLOUD models.

Runs the SAME production code path from this machine:
  engines.llm -> _call("llm_worker.py") -> openai SDK -> dashscope qwen-plus
  adapters.local.rewrite.run(stage=rewrite/title) -> _llm_call
  engines.tts(auto) -> edge-tts online voice
No mocks. No hardcoded credentials: the key is read from the encrypted
keystore via license.keyring, exactly as the running 8765 service does.

Output: JSON report + real artifacts in the evidence dir. Key is NEVER printed.
"""
from __future__ import annotations
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "工程底座" / "发行包" / "爆款口播智能体"
SERVER = PKG / "server"
DATA = PKG / "data"
EVID = ROOT / "工程底座" / "验证证据_ADR0073"
EVID.mkdir(parents=True, exist_ok=True)

os.environ["AIV_DATA_DIR"] = str(DATA)
os.environ.setdefault("PYTHONUTF8", "1")
sys.path.insert(0, str(SERVER))

from adapters.local import engines  # noqa: E402
from license import keyring  # noqa: E402

REPORT = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "tests": [],
          "server": str(SERVER), "python": sys.version.split()[0]}
PASSED = 0
FAILED = 0


def add(name, ok, data=None, err=""):
    global PASSED, FAILED
    rec = {"name": name, "ok": bool(ok), "data": data or {}, "error": err}
    REPORT["tests"].append(rec)
    if ok:
        PASSED += 1
    else:
        FAILED += 1
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", name,
                          json.dumps(data or {}, ensure_ascii=False)[:220]))
    return ok


def mask(s):
    s = str(s or "")
    return (s[:4] + "***" + s[-4:]) if len(s) > 12 else ("<set>" if s else "<empty>")


def cfg_view(c):
    if not c:
        return None
    return {"provider": c.get("provider"),
            "base_url": c.get("base_url"),
            "model": c.get("model"),
            "key_kind": c.get("key_kind"),
            "key_present": bool(c.get("api_key")),
            "key_mask": mask(c.get("api_key")),
            "backend": c.get("backend")}


# ---------------------------------------------------------------- T1
try:
    c = engines.llm_byok()
    add("T1 BYOK 解析出真实云配置", bool(c and c.get("provider") == "dashscope"),
        {"cfg": cfg_view(c)})
except Exception as e:
    add("T1 BYOK 解析出真实云配置", False, err=repr(e))

# ---------------------------------------------------------------- T2
for edition in ("", "cloud", "local"):
    tag = edition or "default"
    try:
        os.environ.pop("AIV_MODEL_EDITION", None)
        if edition:
            os.environ["AIV_MODEL_EDITION"] = edition
        r = engines.resolve_llm()
        if tag == "local":
            ok = r is None  # local edition never reads cloud key
        else:
            ok = bool(r and r.get("provider") in ("dashscope", "builtin", "volcengine"))
        add("T2 resolve_llm edition=%s" % tag, ok, {"cfg": cfg_view(r)})
    except Exception as e:
        add("T2 resolve_llm edition=%s" % tag, False, err=repr(e))
os.environ.pop("AIV_MODEL_EDITION", None)

# ---------------------------------------------------------------- T3
RAW_TEXT = "大家好，今天想跟大家聊一个特别实在的话题：为什么很多人做短视频做了半年，播放量还是上不去。其实问题往往不在设备，也不在剪辑，而在开头那三句话没抓住人。"
llm_result = None
try:
    c = engines.llm_byok()
    t0 = time.time()
    r = engines.llm(system="你是短视频口播文案编辑，请把原文改写成更有钩子的口播稿，只输出改写后的正文，不要解释。",
                    user=RAW_TEXT, base_url=c["base_url"], api_key=c["api_key"],
                    model=c["model"], temperature=0.7, max_tokens=512, timeout=120)
    wall = round(time.time() - t0, 2)
    txt = (r or {}).get("text", "")
    llm_result = {"text": txt, "elapsed_sec": r.get("elapsed_sec"),
                  "wall_sec": wall, "model": r.get("model"),
                  "base_url": r.get("base_url"), "chars": len(txt),
                  "sha256": __import__("hashlib").sha256(txt.encode("utf-8")).hexdigest()[:16]}
    ok = bool(txt) and len(txt) > 20 and txt.strip() != RAW_TEXT
    add("T3 真实云 LLM 直连（qwen-plus）", ok, llm_result)
    (EVID / "cloud_llm_response.json").write_text(
        json.dumps(llm_result, ensure_ascii=False, indent=2), encoding="utf-8")
except Exception as e:
    add("T3 真实云 LLM 直连（qwen-plus）", False,
        err=repr(e) + " | " + traceback.format_exc()[-400:])

# ---------------------------------------------------------------- T4 / T5
from adapters.local import rewrite as rw  # noqa: E402

ART = EVID / "artifacts"
ART.mkdir(parents=True, exist_ok=True)

for stage in ("rewrite", "title"):
    try:
        ctx = {"job_id": "adr0073-%s" % stage, "stage": stage,
               "artifacts_dir": str(ART / stage),
               "params": {"source_text": RAW_TEXT, "rewritten_text": RAW_TEXT}}
        t0 = time.time()
        a = rw.run(ctx)
        wall = round(time.time() - t0, 2)
        p = a.payload or {}
        err = getattr(a, "error", None)
        code = getattr(err, "code", "") if err else ""
        src = p.get("engine_source")
        real = p.get("real")
        if stage == "rewrite":
            body = p.get("rewritten_text", "")
            ok = (code == "" and src == "cloud" and real is True
                  and len(body) > 20 and body.strip() != RAW_TEXT)
            (EVID / "rewrite_output.txt").write_text(body, encoding="utf-8")
        else:
            titles = p.get("titles") or []
            topics = p.get("topics") or []
            ok = (code == "" and src == "cloud" and real is True
                  and len(titles) > 0)
            (EVID / "title_output.json").write_text(
                json.dumps({"titles": titles, "topics": topics, "raw": p.get("raw", "")},
                           ensure_ascii=False, indent=2), encoding="utf-8")
        add("T4/T5 业务链路 stage=%s 真上云" % stage, ok,
            {"error_code": code, "engine_source": src, "real": real,
             "engine": p.get("engine"), "llm_provider": p.get("llm_provider"),
             "elapsed_sec": p.get("elapsed_sec"), "wall_sec": wall,
             "chars": p.get("chars"), "titles": len(p.get("titles") or []),
             "topics": len(p.get("topics") or []),
             "body_sha256": __import__("hashlib").sha256(
                 str(p.get("rewritten_text") or p.get("raw") or "").encode("utf-8")).hexdigest()[:16]})
    except Exception as e:
        add("T4/T5 业务链路 stage=%s 真上云" % stage, False,
            err=repr(e) + " | " + traceback.format_exc()[-400:])

# ---------------------------------------------------------------- T6
try:
    out_wav = str(EVID / "tts_online.wav")
    if Path(out_wav).exists():
        Path(out_wav).unlink()
    t0 = time.time()
    r = engines.tts(text="这是一条云上语音合成链路的本地实测样音。",
                    out_wav=out_wav, voice="zh-CN-YunjianNeural", timeout=90)
    wall = round(time.time() - t0, 2)
    w = Path(out_wav)
    size = w.stat().st_size if w.exists() else 0
    d = {"network": r.get("network"), "voice": r.get("voice"),
         "engine": r.get("engine"), "engine_source": r.get("engine_source"),
         "elapsed_sec": r.get("elapsed_sec"), "wall_sec": wall,
         "wav_bytes": size, "degraded": r.get("degraded")}
    ok = size > 5000
    add("T6 在线 TTS（edge-tts 微软云）真合成", ok, d)
except Exception as e:
    add("T6 在线 TTS（edge-tts 微软云）真合成", False,
        err=repr(e) + " | " + traceback.format_exc()[-400:])

# ---------------------------------------------------------------- T7
try:
    from adapters.cloud import tts as cloud_tts, asr as cloud_asr  # noqa: E402
    results = {}
    for nm, mod in (("tts", cloud_tts), ("asr", cloud_asr)):
        rr = mod.run({"job_id": "adr0073", "adapter": nm})
        er = getattr(rr, "error", None)
        results[nm] = {"code": getattr(er, "code", "") if er else "",
                       "message": getattr(er, "message", "") if er else ""}
    ok = all(v["code"] == "NOT_IMPLEMENTED" for v in results.values())
    add("T7 cloud/* 适配器骨架如实标注（未接通）", ok, results)
except Exception as e:
    add("T7 cloud/* 适配器骨架如实标注（未接通）", False, err=repr(e))

# ---------------------------------------------------------------- T8
try:
    rule = rw._rule_call("你是短视频口播文案编辑", RAW_TEXT)
    rule_txt = rule.get("text", "")
    cloud_txt = ""
    rp = EVID / "rewrite_output.txt"
    if rp.exists():
        cloud_txt = rp.read_text(encoding="utf-8")
    ok = bool(cloud_txt) and cloud_txt.strip() != rule_txt.strip() and rule.get("engine_source") == "local_rule"
    add("T8 云结果 != 规则引擎兜底（不造假）", ok,
        {"rule_engine_source": rule.get("engine_source"),
         "rule_chars": len(rule_txt), "cloud_chars": len(cloud_txt),
         "distinct": cloud_txt.strip() != rule_txt.strip()})
except Exception as e:
    add("T8 云结果 != 规则引擎兜底（不造假）", False, err=repr(e))

REPORT["summary"] = {"passed": PASSED, "failed": FAILED, "total": PASSED + FAILED}
(EVID / "probe_report.json").write_text(
    json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
print("\n=== SUMMARY %d/%d PASS, %d FAIL ===" % (PASSED, PASSED + FAILED, FAILED))
print("report:", EVID / "probe_report.json")
sys.exit(0 if FAILED == 0 else 1)
