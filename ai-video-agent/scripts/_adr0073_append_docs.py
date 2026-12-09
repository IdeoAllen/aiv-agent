# -*- coding: utf-8 -*-
"""ADR-0073: byte-level doc appends + MEMORY.md trim (no Chinese in bytes literals)."""
from __future__ import annotations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MEM = ROOT / ".workbuddy" / "memory" / "MEMORY.md"
README = ROOT / "ai-video-agent" / "docs" / "DECISIONS" / "README.md"
LOG = ROOT / ".workbuddy" / "memory" / "2026-12-01.md"


def replace_once(path: Path, old: str, new: str) -> None:
    b = path.read_bytes()
    o, n = old.encode("utf-8"), new.encode("utf-8")
    cnt = b.count(o)
    if cnt == 0 and b"\r\n" in b:
        o2 = o.replace(b"\n", b"\r\n")
        n2 = n.replace(b"\n", b"\r\n")
        cnt = b.count(o2)
        if cnt == 1:
            o, n = o2, n2
    assert cnt == 1, "anchor count=%d in %s for %r" % (cnt, path.name, old[:40])
    path.write_bytes(b.replace(o, n, 1))
    print("  replaced:", old[:34].replace("\n", "|"))


def append(path: Path, text: str) -> None:
    b = path.read_bytes()
    b = b.rstrip(b"\r\n") + b"\n" + (text + "\n").encode("utf-8")
    path.write_bytes(b)
    print("  appended:", path.name, "+", len(text), "chars")


# ---- 1. trim MEMORY.md back under 3000 ----
print("== trim MEMORY.md ==")
replace_once(MEM,
             "\uff1b**\u754c\u9762\u7edd\u4e0d\u80fd\u6539**\uff1b\n  \u62ff\u4e0d\u51c6\u5148\u53d6\u8bc1\u3002",
             "\uff1b**\u754c\u9762\u7edd\u4e0d\u80fd\u6539**\u3002")
replace_once(MEM,
             "\u7ed3\u679c\u6761\u4ec5 `f.audioUrl` \u51fa\u73b0\uff1b",
             "\u7ed3\u679c\u6761\u4ec5 `f.audioUrl`\uff1b")
replace_once(MEM,
             "  \u706b\u5c71 `ARK_API_KEY` \u7f3a\uff08\u5f53\u524d\u767e\u70bc qwen-plus\uff09\uff1b",
             "  \u706b\u5c71 Key \u7f3a\uff08\u5f53\u524d\u767e\u70bc qwen-plus\uff09\uff1b")
replace_once(MEM,
             "  \u6539\u5b8c\u5199\u5f53\u65e5\u65e5\u5fd7\uff1b**\u4e2d\u6587\u9632\u6c61\u67d3**\u7528\u4e34\u65f6 .py \u5b57\u8282\u66ff\u6362 + count==1 \u56de\u8bfb\u6821\u9a8c\u3002",
             "  \u6539\u5b8c\u5199\u65e5\u5fd7\uff1b**\u4e2d\u6587\u9632\u6c61\u67d3**\u7528\u4e34\u65f6 .py \u5b57\u8282\u66ff\u6362 + count==1 \u6821\u9a8c\u3002")
replace_once(MEM,
             "\u2192\u5b98\u65b9\u9875\uff1b\u514d\u8d39\u5f15\u6d41\u3001\u754c\u9762\u6781\u7b80\u3001\u4e0d\u51fa\u73b0\u7b2c\u4e09\u65b9\u540d\u3002\u8be6\u89c1\u7528\u6237\u7ea7\u8bb0\u5fc6\u3002",
             "\u2192\u5b98\u65b9\u9875\uff1b\u514d\u8d39\u5f15\u6d41\u3001\u754c\u9762\u6781\u7b80\u3001\u4e0d\u51fa\u73b0\u7b2c\u4e09\u65b9\u540d\u3002")
replace_once(MEM,
             "  \u96f6\u6539\u52a8\uff0c\u706b\u5c71\u4e0d\u5220\u4ec5\u515c\u5e95\u3002\u4e09\u6001 24/24\u3001\u4e09\u95e8\u7981 PASS\u300183 \u9879 FAIL 0\u3002\u89c1 ADR-0072\u3002",
             "  \u96f6\u6539\u52a8\uff0c\u706b\u5c71\u4e0d\u5220\u4ec5\u515c\u5e95\u3002\u89c1 ADR-0072\u3002")

# ---- 2. README index ----
print("== append README ==")
append(README,
       "- [ADR-0073 \u4e91\u4e0a\u6a21\u578b\u672c\u5730\u5b9e\u6d4b\u8dd1\u901a](ADR-0073-\u4e91\u4e0a\u6a21\u578b\u672c\u5730\u5b9e\u6d4b\u8dd1\u901a.md) \u2014 "
       "\u6210\u54e5\u300c\u5148\u672c\u5730\u6d4b\u901a\u4e91\u4e0a\u6a21\u578b\u300d\uff1b\u672c\u673a\u76f4\u8fde 10/10 + 8765 E2E 9/9 \u5168 PASS\uff1a"
       "\u767e\u70bc qwen-plus \u771f\u53d1\u8bf7\u6c42\uff08LLM 3.1s / \u6539\u5199 4.1s / \u6807\u9898 2.7s\uff09\u3001edge-tts \u5728\u7ebf\u771f\u51fa 217KB wav\u3001"
       "UI \u4e09\u6001\u4e0e\u906e\u7f69\u8fdb\u5ea6\u3001rewrite/title \u843d\u5e93 engine_source=cloud/real=true/dashscope\uff1b"
       "\u4e91\u7ed3\u679c 162 \u5b57 \u2260 \u89c4\u5219\u5f15\u64ce 78 \u5b57\uff1b\u4e09\u95e8\u7981 PASS\u300183 \u9879 FAIL 0\uff1b"
       "\u672c\u8f6e\u4ea7\u54c1\u4ee3\u7801\u96f6\u6539\u52a8\uff1b\u5982\u5b9e\u6807 cloud/* \u56db\u9002\u914d\u5668\u4ecd NOT_IMPLEMENTED")

# ---- 3. daily log ----
print("== append daily log ==")
LOG_TEXT = """
## ADR-0073 \u00b7 \u4e91\u4e0a\u6a21\u578b\u672c\u5730\u5b9e\u6d4b\u8dd1\u901a\uff08\u6210\u54e5\u300c\u5148\u672c\u5730\u6d4b\u901a\u4e0b\u4e91\u4e0a\u6a21\u578b\u300d\uff09
- \u53ea\u8bfb\u53d6\u8bc1\uff1aKey \u5728 `data/keystore.json` \u2192 `.api_key.dashscope`\uff08Fernet \u52a0\u5bc6\uff0c\u62a5\u544a\u53ea\u5199 key_mask\uff09\uff1b\u8fd0\u884c\u6001 llm-status usable=true / dashscope / qwen-plus\uff1b\u8c03\u7528\u94fe rewrite._llm_call \u2192 engines.resolve_llm \u2192 engines.llm \u2192 llm_worker.py \u2192 openai SDK\uff1b\u968f\u5305 runtime python 3.11.15 \u5e26 openai/httpx\uff0c_PROBE["llm"]="pass"\uff1bTCP 443 0.13s \u901a\uff1b\u706b\u5c71 key_configured=false\u3002
- \u672c\u673a\u76f4\u8fde `_adr0073_cloud_probe.py` 10/10\uff1aBYOK \u89e3\u6790\u767e\u70bc\uff1b\u4e09\u6001 default=cloud=\u767e\u70bc / local \u8fd4\u56de None \u4e0d\u8bfb\u4e91 Key\uff1bLLM \u76f4\u8fde 3.1s/63 \u5b57\uff1b\u4e1a\u52a1 rewrite 4.1s/162 \u5b57 engine_source=cloud\uff1b\u4e1a\u52a1 title 2.7s/2 \u6807\u9898 5 \u8bdd\u9898\uff1bedge-tts \u5728\u7ebf 2.37s/217806 B wav/zh-CN-YunjianNeural/network=true\uff1bcloud/tts+asr \u5982\u5b9e NOT_IMPLEMENTED\uff1b\u4e91 162 \u5b57 \u2260 \u89c4\u5219\u5f15\u64ce 78 \u5b57\u3002
- 8765 E2E `_adr0073_e2e.py` 9/9\uff1a\u771f\u5b9e UI\u300c\u5f00\u59cb\u6539\u5199\u300d\u2192 \u906e\u7f69\u300c\u5f53\u524d\u8fdb\u5ea6 0%\u300d\u2192 199 \u5b57/6.44s\uff1b\u300c\u751f\u6210\u6807\u9898\u548c\u8bdd\u9898\u300d\u2192 1 \u6761/3.28s\uff1bjobs \u843d\u5e93 rewrite/title \u5747 state=succeeded / engine_source=cloud / llm_provider=dashscope / engine=dashscope.aliyuncs.com/qwen-plus / real=true\uff1b\u9879\u76ee\u56de\u5199 199 \u5b57 + titles_json\uff1bpageerror=0\u3002\u4e09\u6001\u622a\u56fe 5 \u5f20\u3002
- \u95e8\u7981\uff1abrand_guard/contract_audit/release_check \u5747 PASS\uff08HARD 0/WARN 4\uff09\uff1b\u5168\u7ad9 83 \u9879 PASS 75 FAIL 0 100%\u3002\u8fd1 40 \u5206\u949f adapters/app/webapp/src \u6539\u52a8\u6570 = 0\uff08\u7eaf\u9a8c\u8bc1\uff0c\u672a\u91cd\u542f\u540e\u7aef\u3001\u65e0\u9700 Ctrl+R\uff09\u3002
- \u8fb9\u754c\uff1a\u6d4b\u901a\u7684\u662f\u5df2\u63a5\u901a\u7684 LLM \u76f4\u8fde + edge-tts \u5728\u7ebf\u4e3b\u94fe\u8def\uff1b\u56db\u4e2a cloud \u9002\u914d\u5668\u4ecd\u9aa8\u67b6\uff1bedge-tts \u514d\u8d39\u975e\u4ed8\u8d39 API\uff1b\u5b8c\u6210\u6001\u300c\u6cd5\u52a1\u5ba1\u6838\u4e2d\u300d\u662f 4.0 showLegalReviewStep 3 \u79d2\u8fc7\u6e21\u975e\u6545\u969c\uff1bAIV_MODEL_EDITION=cloud \u5728 llm-status \u663e\u793a\u4ecd\u9700\u91cd\u542f\uff0c\u4f46\u4e91\u8c03\u7528\u4e0d\u4f9d\u8d56\u8be5\u5f00\u5173\u3002
- \u843d\u76d8\uff1aADR-0073 + README \u7d22\u5f15 + \u672c\u65e5\u5fd7\uff1b\u8bc1\u636e `工程底座/验证证据_ADR0073/`\uff08probe_report.json / E2E/e2e_report.json + 5 \u56fe / \u4e91\u6a21\u578b\u672c\u5730\u6d4b\u901a\u8bc1\u636e\u677f.png / \u771f\u5b9e wav \u4e0e\u6587\u6848\uff09\uff1b\u811a\u672c `_adr0073_{cloud_probe,e2e,evidence}.py`\u3002
"""
append(LOG, LOG_TEXT.strip("\n"))

# ---- 4. verify ----
print("== verify ==")
for p in (MEM, README, LOG):
    t = p.read_text(encoding="utf-8")
    print(" ", p.name, "chars", len(t), "ADR0073", "ADR-0073" in t,
          "tail:", t.strip().splitlines()[-1][:70])
print("MEMORY within3000 =", len(MEM.read_text(encoding="utf-8")) <= 3000)
