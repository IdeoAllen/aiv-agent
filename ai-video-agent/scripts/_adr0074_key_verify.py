# -*- coding: utf-8 -*-
"""ADR-0074: identify & verify the user-supplied API key (no plaintext printed).

Checks:
  T1 key shape via production classify_llm_key (volcengine UUID vs sk- vs feishu)
  T2 sha256 compare with the key currently in the encrypted keystore (dashscope)
  T3 real request against dashscope qwen-plus base_url with THIS key
  T4 probe the SAME key against volcengine Ark base_url (expect auth rejection)
  T5 sha256 compare with every provider slot in keystore (rule out wrong slot)
The literal key is passed via env var AIV_PROBE_KEY so it never lands in a file.
Only masked forms / sha256 prefixes are printed.
"""
from __future__ import annotations
import hashlib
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
EVID = ROOT / "工程底座" / "验证证据_ADR0074"
EVID.mkdir(parents=True, exist_ok=True)

os.environ["AIV_DATA_DIR"] = str(DATA)
os.environ.setdefault("PYTHONUTF8", "1")
sys.path.insert(0, str(SERVER))

from adapters.local import engines  # noqa: E402
from license import keyring  # noqa: E402

KEY = os.environ.get("AIV_PROBE_KEY", "").strip()
REPORT = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "tests": [],
          "key_mask": (KEY[:4] + "***" + KEY[-4:]) if len(KEY) > 12 else "<empty>",
          "key_len": len(KEY),
          "key_sha256_16": hashlib.sha256(KEY.encode()).hexdigest()[:16],
          "python": sys.version.split()[0]}
PASSED = 0
FAILED = 0


def add(name, ok, data=None, err=""):
    global PASSED, FAILED
    rec = {"name": name, "ok": bool(ok), "data": data or {}, "error": err}
    REPORT["tests"].append(rec)
    PASSED += 1 if ok else 0
    FAILED += 0 if ok else 1
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", name,
                          json.dumps(data or {}, ensure_ascii=False)[:240]))
    return ok


def shape(k):
    return hashlib.sha256(k.encode()).hexdigest()[:16] if k else "<empty>"


# ---------------------------------------------------------------- T1
try:
    cls = engines.classify_llm_key(KEY, "https://dashscope.aliyuncs.com/compatible-mode/v1")
    is_sk = KEY.startswith("sk-")
    hex_body = KEY[3:] if is_sk else ""
    is_32hex = len(hex_body) == 32 and all(c in "0123456789abcdef" for c in hex_body.lower())
    add("T1 Key 形态甄别（生产 classify_llm_key）",
        cls.get("usable") is True and cls.get("kind") == "openai-compatible",
        {"kind": cls.get("kind"), "label": cls.get("label"),
         "usable": cls.get("usable"), "reason": cls.get("reason"),
         "starts_with": KEY[:3] if KEY else "", "body_len": len(hex_body),
         "body_is_32hex": is_32hex,
         "verdict": "sk-+32hex = 阿里百炼/DashScope 标准形态；非火山方舟 UUID、非飞书 cli_"})
except Exception as e:
    add("T1 Key 形态甄别", False, err=repr(e))

# ---------------------------------------------------------------- T2
try:
    cur = keyring.get_api_key("dashscope") or ""
    same = hashlib.sha256(cur.encode()).hexdigest() == hashlib.sha256(KEY.encode()).hexdigest()
    add("T2 与当前生效百炼凭证哈希比对", bool(cur) and same,
        {"keystore_dashscope_sha16": shape(cur), "supplied_sha16": shape(KEY),
         "identical": bool(cur) and same,
         "verdict": "相同=就是当前 8765 / ADR-0073 已在用的那把" if same else "不同=另一把 Key"})
except Exception as e:
    add("T2 哈希比对", False, err=repr(e))

# ---------------------------------------------------------------- T3
try:
    import openai
    t0 = time.time()
    cli = openai.OpenAI(
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key=KEY, timeout=40, max_retries=0)
    r = cli.chat.completions.create(
        model="qwen-plus",
        messages=[{"role": "user", "content": "只回复四个字：连通正常"}],
        max_tokens=16, temperature=0)
    wall = round(time.time() - t0, 2)
    txt = (r.choices[0].message.content or "").strip()
    add("T3 用该 Key 真发百炼 qwen-plus 请求", bool(txt),
        {"reply": txt, "model": r.model, "wall_sec": wall,
         "prompt_tokens": getattr(r.usage, "prompt_tokens", None),
         "completion_tokens": getattr(r.usage, "completion_tokens", None),
         "verdict": "真发请求拿到真响应 = Key 有效可用"})
except Exception as e:
    add("T3 真发百炼请求", False, err=repr(e) + " | " + traceback.format_exc()[-300:])

# ---------------------------------------------------------------- T4
try:
    import openai
    t0 = time.time()
    cli = openai.OpenAI(
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        api_key=KEY, timeout=25, max_retries=0)
    err_kind = ""
    try:
        cli.models.list()
        err_kind = "NO_ERROR(unexpected)"
    except Exception as ee:
        err_kind = type(ee).__name__ + ":" + str(ee)[:80]
    wall = round(time.time() - t0, 2)
    rejected = ("AuthenticationError" in err_kind or "401" in err_kind
                or "PermissionDenied" in err_kind or "NotFound" in err_kind)
    add("T4 同 Key 试探火山方舟 base_url（应被拒）", rejected,
        {"error": err_kind, "wall_sec": wall,
         "verdict": "被拒=证实不是火山方舟 Key（火山为 UUID 形态、不同鉴权体系）"})
except Exception as e:
    add("T4 火山试探", False, err=repr(e))

# ---------------------------------------------------------------- T5
try:
    slots = {}
    for pid in ("volcengine", "dashscope", "minimax", "gemini", "elevenlabs"):
        try:
            k = keyring.get_api_key(pid) or ""
            slots[pid] = {"sha16": shape(k), "same_as_supplied": bool(k) and hashlib.sha256(
                k.encode()).hexdigest() == hashlib.sha256(KEY.encode()).hexdigest()}
        except Exception:
            slots[pid] = {"sha16": "<err>", "same_as_supplied": False}
    hit = [p for p, v in slots.items() if v.get("same_as_supplied")]
    add("T5 全 keystore 槽位归属核对", len(hit) == 1 and hit[0] == "dashscope",
        {"slots": slots, "matched_slot": hit,
         "verdict": "唯一命中 dashscope=该 Key 归属阿里百炼，且已存于正确槽位"})
except Exception as e:
    add("T5 槽位核对", False, err=repr(e))

REPORT["summary"] = {"passed": PASSED, "failed": FAILED, "total": PASSED + FAILED}
(EVID / "key_verify_report.json").write_text(
    json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
print("\n=== SUMMARY %d/%d PASS, %d FAIL ===" % (PASSED, PASSED + FAILED, FAILED))
sys.exit(0 if FAILED == 0 else 1)
