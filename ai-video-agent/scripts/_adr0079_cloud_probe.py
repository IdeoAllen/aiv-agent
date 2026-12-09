"""ADR-0079 只读取证：当前生效百炼 Key 真实可用的云端端点。

红线：不回显 Key、不做大额计费（LLM max_tokens=8、TTS 仅 2 字、ASR 只提交空任务）。
输出仅 status / content-type / 响应摘要，用于判定「哪些能真接、哪些只能如实标注边界」。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from license import keyring  # noqa: E402

COMPAT = "https://dashscope.aliyuncs.com/compatible-mode/v1"
NATIVE = "https://dashscope.aliyuncs.com/api/v1/services"


def main() -> int:
    key = keyring.get_api_key("dashscope") or ""
    print("key_configured=", bool(key), "key_len=", len(key))
    if not key:
        print("no key -> skip all probes")
        return 0

    def probe(name, url, payload=None, method="POST", timeout=25, extra=None):
        headers = {"Authorization": "Bearer " + key,
                   "Content-Type": "application/json"}
        if extra:
            headers.update(extra)
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(1200)
                ct = r.headers.get("Content-Type", "")
                text = body.decode("utf-8", "replace") if "json" in ct or "text" in ct \
                    else f"<binary {len(body)} bytes>"
                print(f"[{name}] status={r.status} ct={ct} body={text[:420]}")
                return r.status, text, body, ct
        except urllib.error.HTTPError as e:
            body = e.read(1200).decode("utf-8", "replace")
            print(f"[{name}] HTTP {e.code} body={body[:420]}")
            return e.code, body, b"", ""
        except Exception as e:
            print(f"[{name}] ERR {type(e).__name__}: {str(e)[:220]}")
            return -1, str(e), b"", ""

    probe("llm_chat", COMPAT + "/chat/completions",
          {"model": "qwen-plus", "messages": [{"role": "user", "content": "只回复一个字：好"}],
           "max_tokens": 8})
    probe("model_list", COMPAT + "/models", None, "GET")
    probe("tts_qwen_compat", COMPAT + "/audio/speech",
          {"model": "qwen-tts", "input": "你好", "voice": "Cherry"})
    probe("tts_cosyvoice_native", NATIVE + "/aigc/text2speech/synthesis",
          {"model": "cosyvoice-v1",
           "input": {"text": "你好"},
           "parameters": {"voice": "longxiaochun"}},
          extra={"X-DashScope-Async": "disable"})
    probe("asr_paraformer_submit", NATIVE + "/audio/asr/transcription",
          {"model": "paraformer-v2", "input": {"file_urls": []}},
          extra={"X-DashScope-Async": "enable"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
