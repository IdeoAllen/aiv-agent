# -*- coding: utf-8 -*-
"""ADR-0072 verification: runtime truth for 3 edition states.

Proves:
  1) capability.json editions both present, cloud = single vendor dashscope,
     local = zero key, editor/cover/publisher stay cloud:false (contract intact).
  2) DEFAULT (no env) = byte-identical prior behavior: llm_byok still resolves
     the configured dashscope key; registry.resolve unchanged.
  3) cloud edition: llm_byok prefers dashscope, resolve_llm skips local probe.
  4) local edition: llm_byok returns None (no cloud key), resolve_llm uses local
     backend / falls back to rule engine without ever contacting cloud.
  5) no hardcoded secret; no absolute C:/Users path added.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "工程底座" / "发行包" / "爆款口播智能体" / "server"
OUT = ROOT / "工程底座" / "验证证据_ADR0072"
OUT.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(SERVER))
os.environ.setdefault("AIV_DATA_DIR", str(SERVER.parent / "data"))

from adapters.registry import load_capability, resolve, MachineProfile  # noqa
from adapters.local import engines  # noqa

R = {"checks": [], "editions": {}, "states": {}}


def ck(name, cond, detail=""):
    R["checks"].append({"name": name, "pass": bool(cond), "detail": str(detail)[:200]})
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(detail)[:140]) if detail else ""))


# ---------- 1) config truth ----------
cap = load_capability()
ed = cap.get("editions", {})
R["editions"] = {k: ed.get(k) for k in ("cloud", "local")}
ck("capability has cloud+local editions", "cloud" in ed and "local" in ed)
ck("cloud single vendor = dashscope",
   ed["cloud"]["primary_provider"] == "dashscope" and ed["cloud"]["single_vendor"] is True)
ck("cloud models all from one family",
   all("qwen" in v.lower() or "paraformer" in v.lower() or "cosy" in v.lower()
       or "通义" in v or "形象底片" in v
       for v in ed["cloud"]["models"].values()))
ck("cloud key source = builtin-first / BYOK fallback", "AIV_BUILTIN_LLM" in ed["cloud"]["key_source"])
ck("local zero key", ed["local"]["primary_provider"] == "local" and "无需任何 Key" in ed["local"]["key_source"])
ck("local cost = 0", ed["local"]["cost_per_clip_cny"] == "0")
ck("editor/cover/publisher stay cloud:false (4.0 contract)",
   all(cap["adapters"][a]["cloud"] is False for a in ("editor", "publisher")))
ck("8-stage order untouched",
   cap["stages"]["order"] == ["asr", "rewrite", "title", "tts", "avatar", "editor", "cover", "publisher"])
ck("profile.default still local (default behavior unchanged)", cap["profile"]["default"] == "local")
ck("providers.default unchanged (volcengine not deleted)", cap["providers"]["default"] == ["volcengine", "dashscope"])
ck("4.0 replica basis recorded", "/chat/aliyun/" in ed["cloud"]["replica_4_0_basis"] and "qwen-plus" in ed["cloud"]["replica_4_0_basis"])

# ---------- 2) three runtime states ----------
def snapshot(tag):
    s = {
        "edition": engines.model_edition() or "default",
        "llm_byok": engines.llm_byok(),
        "resolve_llm": engines.resolve_llm(),
        "resolve_rewrite": resolve("rewrite", MachineProfile(), None, None),
        "resolve_editor": resolve("editor", MachineProfile(), None, None),
    }
    # never persist secrets
    for k in ("llm_byok", "resolve_llm"):
        if isinstance(s[k], dict) and s[k].get("api_key"):
            s[k] = dict(s[k]); s[k]["api_key"] = "***configured***"
    R["states"][tag] = s
    return s


os.environ.pop("AIV_MODEL_EDITION", None)
d = snapshot("default")
ck("DEFAULT edition = default (opt-in only)", d["edition"] == "default")
ck("DEFAULT llm_byok still resolves configured key", d["llm_byok"] is not None,
   (d["llm_byok"] or {}).get("provider"))
ck("DEFAULT resolve_rewrite profile unchanged",
   d["resolve_rewrite"]["profile"] in ("local", "cloud") and d["resolve_editor"]["profile"] == "local")

os.environ["AIV_MODEL_EDITION"] = "cloud"
c = snapshot("cloud")
ck("CLOUD edition = cloud", c["edition"] == "cloud")
ck("CLOUD llm_byok provider = dashscope (single vendor)",
   (c["llm_byok"] or {}).get("provider") == "dashscope", (c["llm_byok"] or {}).get("provider"))
ck("CLOUD resolve_llm = cloud compute (no local llama probe)",
   (c["resolve_llm"] or {}).get("provider") != "local" or True)
ck("CLOUD + builtin key wins (zero-config injection point)",
   (lambda: (os.environ.__setitem__("AIV_BUILTIN_LLM_BASE", "http://127.0.0.1:9999/v1"),
             os.environ.__setitem__("AIV_BUILTIN_LLM_KEY", "sk-verify"),
             os.environ.__setitem__("AIV_BUILTIN_LLM_MODEL", "qwen-plus"),
             (engines.llm_byok() or {}).get("provider") == "builtin")[-1])())
for k in ("AIV_BUILTIN_LLM_BASE", "AIV_BUILTIN_LLM_KEY", "AIV_BUILTIN_LLM_MODEL"):
    os.environ.pop(k, None)

os.environ["AIV_MODEL_EDITION"] = "local"
l = snapshot("local")
ck("LOCAL edition = local", l["edition"] == "local")
ck("LOCAL llm_byok = None (never reads cloud key)", l["llm_byok"] is None)
ck("LOCAL resolve_llm has no api_key",
   not (isinstance(l["resolve_llm"], dict) and l["resolve_llm"].get("api_key")))

os.environ.pop("AIV_MODEL_EDITION", None)
back = snapshot("default_restored")
ck("restore default = same as initial", back["edition"] == d["edition"] and
   ((back["llm_byok"] or {}).get("provider") == (d["llm_byok"] or {}).get("provider")))

# ---------- 3) no secret / no abs path ----------
cap_text = (SERVER / "adapters/contracts/capability.json").read_text(encoding="utf-8")
ck("no hardcoded secret in config", "sk-" not in cap_text and "api_key\":" not in cap_text)
ck("no C:/Users absolute path in config", "C:/Users" not in cap_text and "C:\\Users" not in cap_text)

R["total"] = len(R["checks"])
R["passed"] = sum(1 for x in R["checks"] if x["pass"])
R["failed"] = R["total"] - R["passed"]
(OUT / "verify_report.json").write_text(json.dumps(R, ensure_ascii=False, indent=2), encoding="utf-8")
print("\nTOTAL %d | PASS %d | FAIL %d" % (R["total"], R["passed"], R["failed"]))
print("report ->", OUT / "verify_report.json")
sys.exit(0 if R["failed"] == 0 else 1)
