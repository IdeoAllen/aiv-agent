"""ADR-0015 离线自足能力单测：4.0 开关 / 引擎能力探测 / 本地 TTS / 小模型提示词。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from adapters.local import engines, m40, rewrite


class TestM40DisableSwitch(unittest.TestCase):
    """AIV_M40_DISABLE=1 强制离线，不发请求、不拉起 4.0 进程。"""

    def test_disabled_off_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AIV_M40_DISABLE", None)
            self.assertFalse(m40.disabled())

    def test_disabled_short_circuits_all_probes(self):
        env = {"AIV_M40_DISABLE": "1"}
        with patch.dict(os.environ, env, clear=False), \
             patch.object(m40, "_get", side_effect=AssertionError("不应发网络请求")):
            self.assertFalse(m40.online())
            self.assertFalse(m40.tts_ready())
            self.assertFalse(m40.avatar_ready())
            self.assertFalse(m40.ensure_running())
            chk = m40.self_check()
            self.assertTrue(chk["m40_disabled"])
            self.assertFalse(chk["m40_online"])
            self.assertEqual(chk["tts_engine"], "disabled")

    def test_health_reports_disabled_flag(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AIV_M40_DISABLE", None)
            self.assertIn("m40_disabled", m40.self_check())


class TestEngineProbeByNeed(unittest.TestCase):
    """按能力探测：ASR 不再被 TTS 依赖绑架。"""

    def test_probe_table_covers_all_workers(self):
        for need in ("asr", "sapi", "edge", "pillow", "llm"):
            self.assertIn(need, engines._PROBE)

    def test_detect_cache_is_per_need(self):
        engines._CACHE.clear()
        fake = engines.EngineInfo(python="fake.exe")
        engines._CACHE["asr"] = fake
        self.assertIs(engines.detect(need="asr"), fake)
        self.assertNotIn("sapi", engines._CACHE)
        engines._CACHE.clear()


class TestLocalTTSRouting(unittest.TestCase):
    """默认零网络 SAPI；online 才走 edge-tts；auto 可回落且标注。"""

    def _call(self, **kw):
        return kw

    def test_default_is_sapi_with_zero_network(self):
        with patch.dict(os.environ, {"AIV_TTS_ENGINE": "local"}, clear=False), \
             patch.object(engines, "detect", return_value=engines.EngineInfo(python="x")), \
             patch.object(engines, "_call",
                          return_value={"ok": True, "engine": "sapi-local"}) as call:
            r = engines.tts(text="测试", out_wav="a.wav")
        self.assertFalse(r["network"])
        self.assertEqual(call.call_args.args[0], "tts_sapi_worker.py")
        self.assertEqual(call.call_args.kwargs.get("need"), "sapi")

    def test_online_is_explicit_and_flagged(self):
        with patch.dict(os.environ, {"AIV_TTS_ENGINE": "online"}, clear=False), \
             patch.object(engines, "detect", return_value=engines.EngineInfo(python="x")), \
             patch.object(engines, "_call", return_value={"ok": True}) as call:
            r = engines.tts(text="测试", out_wav="a.wav")
        self.assertTrue(r["network"])
        self.assertEqual(call.call_args.args[0], "tts_worker.py")

    def test_auto_falls_back_and_records_reason(self):
        with patch.dict(os.environ, {"AIV_TTS_ENGINE": "auto"}, clear=False), \
             patch.object(engines, "detect", return_value=engines.EngineInfo(python="x")), \
             patch.object(engines, "_call", side_effect=[
                 engines.EngineError("无中文语音"), {"ok": True}]) as call:
            r = engines.tts(text="测试", out_wav="a.wav")
        # ADR-0064：在线音色失败回落本机 SAPI，结果为本地服务，network=False；
        # 回落原因记录在 fallback_reason。
        self.assertFalse(r["network"])
        self.assertIn("无中文语音", r["fallback_reason"])
        self.assertEqual(call.call_count, 2)

    def test_local_failure_is_loud_not_silent(self):
        with patch.dict(os.environ, {"AIV_TTS_ENGINE": "local"}, clear=False), \
             patch.object(engines, "detect", return_value=engines.EngineInfo(python="x")), \
             patch.object(engines, "_call", side_effect=engines.EngineError("SAPI 缺失")):
            with self.assertRaises(engines.EngineError):
                engines.tts(text="测试", out_wav="a.wav")


class TestPluggableLocalLLM(unittest.TestCase):
    """本地 LLM 不再硬绑 Ollama。"""

    def test_gguf_backend_wins_over_ollama(self):
        with patch.dict(os.environ, {"AIV_LLM_GGUF": __file__,
                                    "AIV_LOCAL_LLM_BACKEND": "auto"}, clear=False), \
             patch.object(engines, "_http_json", return_value=None), \
             patch("importlib.util.find_spec", return_value=object()):
            cfg = engines.local_llm_config()
        self.assertEqual(cfg["backend"], "gguf")
        self.assertEqual(cfg["base_url"], "in-process")

    def test_ollama_is_last_resort(self):
        # ADR-0064/0072：零配置包不主动探测本机常驻服务；Ollama 仅在显式配置
        # AIV_LOCAL_LLM_URL 后作为最后可用后端被探测。
        with patch.dict(os.environ, {"AIV_LLM_GGUF": "",
                                    "AIV_LOCAL_LLM_BACKEND": "auto",
                                    "AIV_LOCAL_LLM_URL": "http://127.0.0.1:11434"},
                        clear=False), \
             patch.object(engines, "_http_json",
                          return_value={"models": [{"name": "qwen2.5vl:7b"}]}):
            cfg = engines.local_llm_config()
        self.assertEqual(cfg["backend"], "ollama")
        self.assertEqual(cfg["model"], "qwen2.5vl:7b")

    def test_no_backend_returns_none(self):
        with patch.dict(os.environ, {"AIV_LLM_GGUF": "",
                                    "AIV_LOCAL_LLM_BACKEND": "auto"}, clear=False), \
             patch.object(engines, "_http_json", return_value=None), \
             patch.object(engines, "llm_byok", return_value=None):
            self.assertIsNone(engines.local_llm_config())
            self.assertIsNone(engines.resolve_llm())

    def test_resolve_llm_carries_backend(self):
        with patch.dict(os.environ, {}, clear=False), \
             patch.object(engines, "local_llm_config",
                          return_value={"backend": "openai",
                                        "base_url": "http://127.0.0.1:8080",
                                        "model": "qwen3-0.6b"}):
            cfg = engines.resolve_llm()
        self.assertEqual(cfg["backend"], "openai")
        self.assertEqual(cfg["provider"], "local")


class TestCompactPrompts(unittest.TestCase):
    """小模型裁剪提示词：默认不变，显式/gguf 才切换。"""

    def test_default_uses_verbatim_40_prompt(self):
        with patch.dict(os.environ, {}, clear=False):
            for k in ("AIV_LLM_COMPACT", "AIV_LLM_PREFER"):
                os.environ.pop(k, None)
            with patch.object(engines, "resolve_llm",
                              return_value={"provider": "local",
                                            "backend": "ollama"}):
                self.assertEqual(rewrite._prompt_name("rewrite.md"), "rewrite.md")
                self.assertEqual(rewrite._prompt_name("title.md"), "title.md")

    def test_explicit_compact_switches_both(self):
        with patch.dict(os.environ, {"AIV_LLM_COMPACT": "1"}, clear=False):
            self.assertEqual(rewrite._prompt_name("rewrite.md"),
                             "rewrite.compact.md")
            self.assertEqual(rewrite._prompt_name("title.md"),
                             "title.compact.md")

    def test_gguf_auto_enables_compact(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AIV_LLM_COMPACT", None)
            os.environ.pop("AIV_LLM_PREFER", None)
            with patch.object(engines, "resolve_llm",
                              return_value={"backend": "gguf"}):
                self.assertTrue(rewrite.compact_prompts())

    def test_compact_files_parse_and_keep_placeholders(self):
        for name, key in (("rewrite.compact.md", "{{content}}"),
                          ("title.compact.md", "{{rewritten_text}}")):
            s, u = rewrite._load_prompt(name)
            self.assertTrue(s)
            self.assertIn(key, u)
            self.assertLess(len(s), 900)

    def test_compact_rewrite_still_cleans_output(self):
        with patch.dict(os.environ, {"AIV_LLM_COMPACT": "1"}, clear=False), \
             patch.object(rewrite, "_llm_call", return_value={
                 "text": "```text\n1. 你有没有想过？\n2、其实就三点。\n```",
                 "provider": "local", "engine_source": "local",
                 "base_url": "x", "model": "m"}):
            art = rewrite.run({"job_id": "t", "stage": "rewrite",
                               "params": {"source_text": "今天聊个小技巧"}})
        self.assertIsNone(art.error)
        out = art.payload["rewritten_text"]
        self.assertNotIn("\n", out)
        self.assertNotIn("？", out)
        self.assertIn("，", out)
        self.assertIn("裁剪版", art.payload["prompt"])


class TestAvatarExpressivity(unittest.TestCase):
    """ADR-0015 补充：4.0 表现力开关可配置透传，默认行为不变。

    反编译证据：参考实现前端 metaHumanVideo payload 含 use_action_generalization /
    use_super_resolution / type / batch_size。此前写死 False 且无入口。
    """

    def test_defaults_match_previous_hardcoded_values(self):
        keys = ("AIV_M40_SUPER_RESOLUTION", "AIV_M40_ACTION_GENERALIZATION",
                "AIV_M40_VIDEO_TYPE", "AIV_M40_BATCH_SIZE")
        with patch.dict(os.environ, {}, clear=False):
            for k in keys:
                os.environ.pop(k, None)
            ex = m40.avatar_expressivity()
        self.assertFalse(ex["use_super_resolution"])
        self.assertFalse(ex["use_action_generalization"])
        self.assertEqual(ex["video_type"], "sync")
        self.assertEqual(ex["batch_size"], 2)

    def test_env_enables_action_generalization(self):
        with patch.dict(os.environ, {"AIV_M40_ACTION_GENERALIZATION": "1",
                                    "AIV_M40_SUPER_RESOLUTION": "true"}, clear=False):
            ex = m40.avatar_expressivity()
        self.assertTrue(ex["use_action_generalization"])
        self.assertTrue(ex["use_super_resolution"])

    def test_params_override_env(self):
        with patch.dict(os.environ, {"AIV_M40_ACTION_GENERALIZATION": "1"}, clear=False):
            ex = m40.avatar_expressivity(use_action_generalization=False)
        self.assertFalse(ex["use_action_generalization"])

    def test_avatar_video_payload_carries_expressivity(self):
        seen = {}

        def fake_post(path, payload, timeout=30):
            seen.update(payload)
            return {"code": 0}

        with patch.object(m40, "_post", side_effect=fake_post), \
             patch.object(m40, "_get", return_value={
                 "data": {"status": "done", "urlData": "http://x/a.mp4"}}):
            url = m40.avatar_video(
                audio_url="http://self/a.wav", name="示例形象.mp4",
                expressivity={"use_action_generalization": True,
                              "use_super_resolution": True,
                              "video_type": "sync", "batch_size": 4})
        self.assertEqual(url, "http://x/a.mp4")
        self.assertTrue(seen["use_action_generalization"])
        self.assertTrue(seen["use_super_resolution"])
        self.assertEqual(seen["batch_size"], 4)
        self.assertEqual(seen["meta_human_name"], "示例形象.mp4")

    def test_tts_payload_carries_vocal_expressivity(self):
        seen = {}

        def fake_post(path, payload, timeout=30):
            seen.update(payload)
            return {"code": 0}

        with patch.object(m40, "_post", side_effect=fake_post), \
             patch.object(m40, "_get", return_value={
                 "data": {"status": "done", "url": "http://x/a.wav"}}):
            url = m40.tts(text="测试", prompt_audio_url="http://self/v.wav",
                          emotion="高兴", pause1=0.2, pause2=0.5,
                          tts_type="pro", speed=1.2)
        self.assertEqual(url, "http://x/a.wav")
        self.assertEqual(seen["emo"], "高兴")
        self.assertEqual(seen["pause"], {"pause1": 0.2, "pause2": 0.5})
        self.assertEqual(seen["tts_type"], "pro")
        self.assertEqual(seen["speed"], 1.2)

    def test_tts_defaults_unchanged(self):
        seen = {}

        def fake_post(path, payload, timeout=30):
            seen.update(payload)
            return {"code": 0}

        with patch.object(m40, "_post", side_effect=fake_post), \
             patch.object(m40, "_get", return_value={
                 "data": {"status": "done", "url": "http://x/a.wav"}}):
            m40.tts(text="测试", prompt_audio_url="http://self/v.wav")
        self.assertEqual(seen["emo"], "")
        self.assertEqual(seen["pause"], {"pause1": 0, "pause2": 0})
        self.assertEqual(seen["tts_type"], "direct")
        self.assertEqual(seen["speed"], 1.0)


if __name__ == "__main__":
    unittest.main()
