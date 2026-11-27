"""本地 mock 验证：内置 Key 零配置 + 4.0 prompt1 改写链路（不连任何真实云、零花费）。

用法：python scripts/verify_builtin_llm.py

在进程内起一个 127.0.0.1 随机端口的 OpenAI 兼容 mock，用 AIV_BUILTIN_LLM_*
环境变量注入「产品内置 Key」，真跑 adapters.local.rewrite.run() 的 rewrite/title
两个分支，并校验：三级 Key 解析、4.0 prompt1 完整送达、单段纯净输出、
无 Key 时明确报错（不静默降级）。全程不写任何账号状态、不落第三方凭证。
"""
from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RECEIVED: list[dict] = []
REPLY = {
    "rewrite": (
        "你有没有想过，为什么同一条街上的小吃店，有的排队有的没人进，"
        "其实差别就三点，选品，位置，还有回头客，"
        "今天我把自己踩过的坑全说出来，看完你少走两年弯路。"),
    "title": json.dumps({
        "titles": ["小吃店老板不会告诉你的三件事", "为什么你的店没人进"],
        "topics": ["小吃店", "创业", "选品", "位置", "回头客"],
    }, ensure_ascii=False),
}


class MockLLM(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        RECEIVED.append({"path": self.path, "body": body})
        msgs = body.get("messages") or []
        sysmsg = next((m.get("content", "") for m in msgs
                       if m.get("role") == "system"), "")
        text = REPLY["rewrite"] if "黄金三秒" in sysmsg else REPLY["title"]
        out = {
            "id": "chatcmpl-mock", "object": "chat.completion", "created": 0,
            "model": body.get("model", "mock"),
            "choices": [{"index": 0,
                         "message": {"role": "assistant", "content": text},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0,
                      "total_tokens": 0},
        }
        data = json.dumps(out, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


ENV_KEYS = ("AIV_BUILTIN_LLM_BASE", "AIV_BUILTIN_LLM_KEY",
            "AIV_BUILTIN_LLM_MODEL")


def main() -> int:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockLLM)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    ok = 0
    try:
        from adapters.local import engines, rewrite

        # ---- 1) 默认（无内置注入）不误启用 ----
        with patch.dict(os.environ, {}, clear=False):
            for k in ENV_KEYS:
                os.environ.pop(k, None)
            assert engines.llm_builtin() is None, "无注入时不应启用内置 Key"
        print("[OK] 1 默认无内置 Key → llm_builtin() = None（行为等同纯 BYOK）")
        ok += 1

        # ---- 2) 注入后三级解析命中内置 ----
        os.environ["AIV_BUILTIN_LLM_BASE"] = f"http://127.0.0.1:{port}/v1"
        os.environ["AIV_BUILTIN_LLM_KEY"] = "sk-mock-local"
        os.environ["AIV_BUILTIN_LLM_MODEL"] = "mock-model"
        cfg = engines.llm_byok()
        assert cfg and cfg["provider"] == "builtin", cfg
        assert cfg["base_url"].startswith("http://127.0.0.1:"), cfg
        print("[OK] 2 内置 Key 三级解析命中：provider=builtin / model=mock-model")
        ok += 1

        # ---- 3) rewrite 真跑（含 llm_worker 子进程 + openai SDK）----
        art = rewrite.run({
            "job_id": "verify-builtin", "stage": "rewrite",
            "params": {"source_text": "今天教大家一个做小吃的小技巧",
                       "persona_info": "南京小吃店老板，实在人，说话直"},
        })
        assert art.error is None, art.error
        p = art.payload
        assert p["llm_provider"] == "builtin", p
        assert p["prompt"].startswith("compat/prompt1"), p
        assert "\n" not in p["rewritten_text"], "输出必须是单段"
        assert "？" not in p["rewritten_text"] and "#" not in p["rewritten_text"]
        print("[OK] 3 rewrite 真实产出（单段纯净 %d 字）：%s…"
              % (p["chars"], p["rewritten_text"][:36]))
        ok += 1

        # ---- 4) 4.0 prompt1 完整送达 LLM ----
        req = RECEIVED[-1]
        assert req["path"].endswith("/chat/completions"), req["path"]
        sysmsg = next(m["content"] for m in req["body"]["messages"]
                      if m["role"] == "system")
        for frag in ("# 角色", "# 技能", "## 技能1：降低重复度",
                     "黄金三秒", "重复度低于 40%", "# 限制：",
                     "抖音违禁词库V2026.5"):
            assert frag in sysmsg, "prompt1 缺片段: " + frag
        usermsg = next(m["content"] for m in req["body"]["messages"]
                       if m["role"] == "user")
        assert "南京小吃店老板" in usermsg and "做小吃的小技巧" in usermsg
        print("[OK] 4 4.0 prompt1 完整送达（system %d 字），人设与原文注入到位"
              % len(sysmsg))
        ok += 1

        # ---- 5) title 真跑 ----
        art2 = rewrite.run({
            "job_id": "verify-builtin", "stage": "title",
            "params": {"rewritten_text": p["rewritten_text"]},
        })
        assert art2.error is None, art2.error
        assert len(art2.payload["titles"]) == 2 and len(art2.payload["topics"]) == 5
        print("[OK] 5 title 真实产出：%s | %s"
              % (art2.payload["titles"], art2.payload["topics"]))
        ok += 1

        # ---- 6) 无任何 Key 时明确报错（不静默降级、不假装成功）----
        with patch.dict(os.environ, {}, clear=False):
            for k in ENV_KEYS:
                os.environ.pop(k, None)
            art3 = rewrite.run({
                "job_id": "verify-builtin", "stage": "rewrite",
                "params": {"source_text": "今天教大家一个做小吃的小技巧"},
            })
            assert art3.error is not None, "无 Key 时必须失败"
            assert art3.error.code == "ENGINE_UNAVAILABLE", art3.error.code
            assert "模型配置" in art3.error.message
        print("[OK] 6 无 Key → ENGINE_UNAVAILABLE 明确指引，不静默降级")
        ok += 1

        print("\nALL OK (%d/6) — 内置 Key 零配置链路 + 4.0 prompt1 照搬全通" % ok)
        return 0
    except AssertionError as e:
        print("[FAIL] 断言失败：", e)
        return 1
    except Exception as e:
        print("[FAIL] %s: %s" % (type(e).__name__, e))
        return 1
    finally:
        srv.shutdown()


if __name__ == "__main__":
    sys.exit(main())
