"""随包本地 LLM 准备与自检（ADR-0013 Phase 2 / ADR-0015）。

**本脚本不下载任何权重、不安装任何包、不修改用户环境**，只做三件事：
1. `--check`   盘点本机可用的本地 LLM 后端（gguf / openai 兼容服务 / ollama）
2. `--plan`    输出随包小模型的选型、许可证、体积与配置片段（可复制进打包脚本）
3. `--verify`  校验一个已存在的 GGUF 文件与 llama_cpp 运行时是否可用

设计取舍：
- 权重下载与 llama-cpp-python 安装属于「发布方打包时一次性动作」，不塞进
  开发期脚本偷偷执行——用户红线：不下载、不装包、不改环境。
- 标准包白名单见 docs/本地权重许可证核对表.md，只认 Apache-2.0。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 随包候选：Apache-2.0、可商用再分发、无月活上限
CANDIDATES = [
    {"model": "Qwen3-0.6B Q4_K_M GGUF", "size_mb": 397,
     "license": "Apache-2.0", "ctx": 2048,
     "note": "包体最小，需配 rewrite.compact.md / title.compact.md 裁剪提示词"},
    {"model": "Qwen3-1.7B Q4_K_M GGUF", "size_mb": 1100,
     "license": "Apache-2.0", "ctx": 4096,
     "note": "效果更稳，包体 +700MB，建议 4GB 内存以上机型"},
]


def _probe(url: str, timeout: float = 2.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def check() -> dict:
    from adapters.local import engines
    cfg = engines.local_llm_config()
    ollama = _probe(os.environ.get("AIV_LOCAL_LLM_URL",
                                  "http://127.0.0.1:11434") + "/api/tags")
    openai = _probe(os.environ.get("AIV_LOCAL_LLM_OPENAI_URL",
                                  "http://127.0.0.1:8080") + "/v1/models")
    gguf = os.environ.get("AIV_LLM_GGUF", "").strip()
    return {
        "resolved_backend": cfg,
        "llama_cpp_installed": importlib.util.find_spec("llama_cpp") is not None,
        "gguf_path": gguf,
        "gguf_exists": bool(gguf and Path(gguf).is_file()),
        "ollama_online": bool(ollama and ollama.get("models")),
        "openai_compatible_online": bool(openai and openai.get("data")),
        "prompt_compact": os.environ.get("AIV_LLM_COMPACT", "(auto)"),
    }


def plan() -> dict:
    return {
        "candidates": CANDIDATES,
        "runtime": "llama-cpp-python（随包 wheel）或 llama.cpp server（OpenAI 兼容）",
        "license_checklist": "docs/本地权重许可证核对表.md（白名单仅 Apache-2.0）",
        "env_for_inprocess": {
            "AIV_LOCAL_LLM_BACKEND": "gguf",
            "AIV_LLM_GGUF": "<随包 .gguf 绝对路径>",
            "AIV_LLM_COMPACT": "1",
        },
        "env_for_server": {
            "AIV_LOCAL_LLM_BACKEND": "openai",
            "AIV_LOCAL_LLM_OPENAI_URL": "http://127.0.0.1:8080",
        },
        "acceptance": [
            "关闭 Ollama（或设 AIV_LOCAL_LLM_BACKEND=gguf）后 rewrite/title 仍成功",
            "engine_source=local 且 payload.prompt 带「小模型裁剪版」标记",
            "改写结果满足单段纯净 / 200 字内；标题 2 条 + 话题 5 个",
            "全链路 8/8 succeeded，零云 Key、零按量费",
        ],
    }


def verify(gguf: str) -> dict:
    p = Path(gguf)
    out = {"path": str(p), "exists": p.is_file(),
           "size_mb": round(p.stat().st_size / 1024 / 1024, 1) if p.is_file() else 0,
           "llama_cpp_installed": importlib.util.find_spec("llama_cpp") is not None}
    if out["exists"] and out["llama_cpp_installed"]:
        try:
            from llama_cpp import Llama
            llm = Llama(model_path=str(p), n_ctx=2048, verbose=False)
            r = llm.create_chat_completion(
                messages=[{"role": "user", "content": "只回复：OK"}],
                max_tokens=8, temperature=0)
            out["smoke"] = ((r.get("choices") or [{}])[0]
                            .get("message", {}).get("content", "")).strip()[:40]
            out["ok"] = bool(out["smoke"])
        except Exception as e:
            out["ok"] = False
            out["error"] = f"{type(e).__name__}: {e}"
    else:
        out["ok"] = False
        out["error"] = ("缺少 GGUF 文件或 llama-cpp-python 未安装；"
                        "按 --plan 的输出由发布方在打包时准备")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--verify", metavar="GGUF_PATH")
    a = ap.parse_args()
    if a.verify:
        print(json.dumps(verify(a.verify), ensure_ascii=False, indent=2))
    elif a.plan:
        print(json.dumps(plan(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(check(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
