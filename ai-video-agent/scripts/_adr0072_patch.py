# -*- coding: utf-8 -*-
"""ADR-0072 dual-edition model config: byte-level patch (no CJK in bytes literals).

Config layer additive only. UI / 8-stage contract / scheduler / DB untouched.
Default (no AIV_MODEL_EDITION) stays byte-identical -> zero regression.
Idempotent: each anchor must match exactly once.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "ai-video-agent"
PKG = ROOT / "工程底座" / "发行包" / "爆款口播智能体" / "server"


def U(s: str) -> bytes:
    return s.encode("utf-8")


# ---- 1) capability.json: add editions (declarative, additive) ----
ED = U(r'''  "editions": {
    "_note": "ADR-0072：模型配置的两个发行版本，共用同一份代码库、8-stage 契约与 4.0 界面，仅算力来源/体积/终端不同。由打包时注入 AIV_MODEL_EDITION 选择，默认空=保持既有本地优先行为。不新增任何界面控件。",
    "selected_by": "AIV_MODEL_EDITION=cloud|local（环境变量，后台生效）",
    "cloud": {
      "name": "云端版",
      "primary_provider": "dashscope",
      "single_vendor": true,
      "single_vendor_note": "算力尽可能从一家出：阿里百炼一家覆盖 LLM/TTS/ASR，单 Key、单账单、单 OpenAI 兼容 base_url；火山方舟保留为可选兜底，不删除 2026-11-28 已拍板成果。",
      "replica_4_0_basis": "4.0 index-D6FiXhm3.js：/chat/aliyun/ + /text/bailian_app/ + model||'qwen-plus'，文案主云商即阿里云百炼；ModelsPage 云服务选择同为系统自带/阿里云/ElevenLabs。",
      "key_source": "厂商内置代付 AIV_BUILTIN_LLM_{BASE,KEY,MODEL}（客户零配置）优先，客户 BYOK 兜底",
      "models": {
        "asr": "Paraformer / 通义听悟",
        "rewrite": "qwen-plus",
        "title": "qwen-plus",
        "tts": "Qwen-TTS / CosyVoice",
        "avatar": "形象底片 + 音频合成（不接按秒计费数字人）"
      },
      "local_only": ["editor", "cover", "publisher"],
      "local_only_reason": "capability.json adapters 契约恒 cloud:false：ffmpeg/Pillow 纯 CPU 留客户机省云成本；发布依赖浏览器登录态不能上云。",
      "deploy": "部署云端一套，纯 Web 0 安装 / 瘦 Electron",
      "terminals": ["桌面", "Pad", "手机"],
      "cost_per_clip_cny": "0.11~0.24"
    },
    "local": {
      "name": "本地版",
      "primary_provider": "local",
      "single_vendor": true,
      "key_source": "无需任何 Key，零联网",
      "models": {
        "asr": "本机 faster-whisper / ggml-small",
        "rewrite": "本机 Qwen3 GGUF（llama.cpp / Ollama）",
        "title": "本机 Qwen3 GGUF",
        "tts": "SAPI5 离线 / edge-tts 在线多音色兜底",
        "avatar": "形象底片 + ffmpeg 合成"
      },
      "deploy": "客户本机安装，安装包大（含本地大模型权重）",
      "terminals": ["桌面"],
      "cost_per_clip_cny": "0",
      "weight_note": "发行包当前未随 .gguf 权重；带权重则本地大模型出片，无权重时改写/标题回落内置规则引擎并如实标 engine_source=local_rule，绝不造假文案。"
    }
  },

''')

cap_rel = "adapters/contracts/capability.json"
for base in (SRC, PKG):
    p = base / cap_rel
    b = p.read_bytes()
    if b'  "editions": {' in b:
        print("SKIP editions already present:", p)
        continue
    anchor = b'\n  "profile": {\n'
    assert b.count(anchor) == 1, (p, b.count(anchor))
    p.write_bytes(b.replace(anchor, b"\n" + ED + b'  "profile": {\n', 1))
    print("OK editions ->", p)

# ---- 2) config.py: MODEL_EDITION ----
CFG_OLD = b'CAPABILITY_PATH = CONTRACTS_DIR / "capability.json"\n'
CFG_NEW = (b'CAPABILITY_PATH = CONTRACTS_DIR / "capability.json"\n'
           b'# ADR-0072: two model config editions; empty by default = zero regression.\n'
           b'MODEL_EDITION = os.environ.get("AIV_MODEL_EDITION", "").strip().lower()\n')
for base in (SRC, PKG):
    p = base / "app/config.py"
    b = p.read_bytes()
    if b"MODEL_EDITION =" in b:
        print("SKIP MODEL_EDITION already present:", p)
        continue
    assert b.count(CFG_OLD) == 1, (p, b.count(CFG_OLD))
    p.write_bytes(b.replace(CFG_OLD, CFG_NEW, 1))
    print("OK MODEL_EDITION ->", p)

# ---- 3) engines.py: model_edition() + llm_byok/resolve_llm ----
ENG_OLD_1 = b'BUILTIN_LLM_ENV = {\n'
ENG_NEW_1 = (b'# ADR-0072: edition selector. Empty default keeps prior behavior verbatim.\n'
             b'def model_edition() -> str:\n'
             b'    v = os.environ.get("AIV_MODEL_EDITION", "").strip().lower()\n'
             b'    return v if v in ("cloud", "local") else ""\n'
             b'\n'
             b'\n'
             b'BUILTIN_LLM_ENV = {\n')

ENG_OLD_2 = b'''    skipped: list = []
    for provider, info in LLM_PROVIDERS.items():
'''
ENG_NEW_2 = b'''    edition = model_edition()
    if edition == "local":
        # ADR-0072 local edition: never read any cloud key.
        return None
    providers = LLM_PROVIDERS
    if edition == "cloud":
        # Single vendor first: dashscope; volcengine kept as fallback only.
        providers = {k: LLM_PROVIDERS[k] for k in ("dashscope", "volcengine")
                     if k in LLM_PROVIDERS}
    skipped: list = []
    for provider, info in providers.items():
'''

ENG_OLD_3 = b'''    prefer = os.environ.get("AIV_LLM_PREFER", _LLM_PREFER).strip().lower()
    if prefer != "cloud":
'''
ENG_NEW_3 = b'''    prefer = os.environ.get("AIV_LLM_PREFER", _LLM_PREFER).strip().lower()
    if model_edition() == "cloud":
        # ADR-0072 cloud edition: force cloud compute, skip local backend probe.
        prefer = "cloud"
    if prefer != "cloud":
'''

for base in (SRC, PKG):
    p = base / "adapters/local/engines.py"
    b = p.read_bytes()
    if b"def model_edition()" in b:
        print("SKIP model_edition already present:", p)
        continue
    for old, new, tag in ((ENG_OLD_1, ENG_NEW_1, "model_edition"),
                          (ENG_OLD_2, ENG_NEW_2, "llm_byok"),
                          (ENG_OLD_3, ENG_NEW_3, "resolve_llm")):
        assert b.count(old) == 1, (p, tag, b.count(old))
        b = b.replace(old, new, 1)
    p.write_bytes(b)
    print("OK engines 3 patches ->", p)

# ---- 4) models.py: llm-status expose edition/editions (read-only) ----
MOD_OLD = b'''    act = eng.llm_byok() or {}
    return {"active": ({k: act.get(k) for k in
                        ("provider", "base_url", "model", "key_kind", "key_label")}
                       if act else None),
            "items": items,
'''
MOD_NEW = b'''    act = eng.llm_byok() or {}
    return {"active": ({k: act.get(k) for k in
                        ("provider", "base_url", "model", "key_kind", "key_label")}
                       if act else None),
            "edition": eng.model_edition() or "default",
            "editions": cap.get("editions") or {},
            "items": items,
'''
for base in (SRC, PKG):
    p = base / "app/routers/models.py"
    b = p.read_bytes()
    if b'"edition": eng.model_edition()' in b:
        print("SKIP models llm-status already patched:", p)
        continue
    assert b.count(MOD_OLD) == 1, (p, b.count(MOD_OLD))
    p.write_bytes(b.replace(MOD_OLD, MOD_NEW, 1))
    print("OK models llm-status ->", p)

print("DONE")
