"""LLM worker：改写 / 标题话题 · 复用本机 3.11 venv（openai SDK）。

主后端 3.13 不装 LLM 依赖；经 engines.py 子进程调用本 worker。
BYOK 云直连（OpenAI 兼容：百炼 dashscope / 火山 ark；ADR-0009：
不自建本地模型），base_url / api_key / model 由调用方显式注入。

用法（与 asr/tts worker 同约定）：
    python llm_worker.py --payload '{"system":..., "user":..., "base_url":..., ...}'
输出：stdout 最后一行 JSON {"ok":true, "text":..., "elapsed_sec":...}
"""
from __future__ import annotations

import argparse
import json
import sys
import time


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    args = ap.parse_args()
    try:
        p = json.loads(args.payload)
    except json.JSONDecodeError as e:
        print(json.dumps({"ok": False, "error": f"payload JSON 无效: {e}"}, ensure_ascii=False))
        return 2

    base_url = p.get("base_url") or ""
    api_key = p.get("api_key") or ""
    model = p.get("model") or ""
    system = p.get("system") or ""
    user = p.get("user") or ""
    temperature = float(p.get("temperature", 0.7))
    max_tokens = int(p.get("max_tokens", 1024))
    timeout = float(p.get("timeout", 240))

    if not user.strip():
        print(json.dumps({"ok": False, "error": "user prompt 为空"}, ensure_ascii=False))
        return 2
    if not base_url or not api_key or not model:
        print(json.dumps({"ok": False, "error":
                          "缺少 base_url / api_key / model（BYOK 云直连必需）"},
                         ensure_ascii=False))
        return 2

    t0 = time.time()
    try:
        from openai import OpenAI
        client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)
        messages = []
        if system.strip():
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user})
        r = client.chat.completions.create(
            model=model, messages=messages,
            temperature=temperature, max_tokens=max_tokens)
        text = (r.choices[0].message.content or "").strip() if r.choices else ""
        if not text:
            raise RuntimeError("模型返回空内容")
        print(json.dumps({"ok": True, "text": text,
                          "elapsed_sec": round(time.time() - t0, 1),
                          "model": model, "base_url": base_url},
                         ensure_ascii=False))
        return 0
    except Exception as e:
        msg = str(e)
        if any(k in msg.lower() for k in ("connection", "refused", "timeout", "timed out")):
            hint = "（云 API 连接失败：检查网络或 API Key 是否有效）"
        else:
            hint = ""
        print(json.dumps({"ok": False, "error": f"{msg[:600]}{hint}"},
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
