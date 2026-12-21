"""声音库渠道化单测：MiniMax 系统音色 + 百炼 CosyVoice 系统音色共存。

覆盖（纯离线，不发网络请求、不碰真实 data 目录）：
- 内置声音库同时含两家渠道的音色，历史 8 条 MiniMax id 一条不少；
- ``preferred_state`` 的默认音色按「渠道是否已配 Key」排序，百炼可用时优先；
- ``scheduler._voice_channel / _tts_route`` 按所选音色的渠道决定 provider，
  且没有百炼音色时原有 MiniMax 判定逐字不变；
- 百炼系统音色直传合成：不当作复刻样本（不调 create_voice）。
"""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import time
import types
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="aiv-voice-channel-"))

from app import db  # noqa: E402
from app.routers import media  # noqa: E402
from app.services import scheduler  # noqa: E402
from adapters.cloud import _dashscope as ds  # noqa: E402
from adapters.cloud import tts as cloud_tts  # noqa: E402
from adapters.local import tts as local_tts  # noqa: E402
from license import keyring  # noqa: E402

_MALE_SYS = "sys:male-qn-jingying"
_DS_MALE = "sys:dashscope:longanyang"
_DS_FEMALE = "sys:dashscope:longanhuan_v3"


def _wav_bytes(frames: int = 4800) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


class _KeyStore:
    """把 keyring 指到临时文件，避免读写真实 data/keystore.json。"""

    def __enter__(self):
        self._old = keyring._STORE
        keyring._STORE = TMP / "keystore.json"
        keyring._STORE.write_text("{}", encoding="utf-8")
        return self

    def __exit__(self, *exc):
        keyring._STORE = self._old
        return False


class TestSystemVoiceLibrary(unittest.TestCase):
    def test_minimax_ids_kept(self):
        ids = [v["id"] for v in media.SYSTEM_VOICES]
        for old in (_MALE_SYS, "sys:male-qn-qingse", "sys:male-qn-badao",
                    "sys:presenter_male", "sys:female-shaonv", "sys:female-yujie",
                    "sys:female-chengshu", "sys:presenter_female"):
            self.assertIn(old, ids)
        self.assertEqual(8, len([i for i in ids if not i.startswith("sys:dashscope:")]))

    def test_dashscope_voices_declare_channel(self):
        rows = [v for v in media.SYSTEM_VOICES if v["id"].startswith("sys:dashscope:")]
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual({"male", "female"}, {v["gender"] for v in rows})
        for v in rows:
            self.assertEqual("dashscope", v["provider"])
            self.assertTrue(v["provider_voice_id"])
            self.assertTrue(v["provider_model"].startswith("cosyvoice"))
            # 名称/描述是产品化称呼，不暴露渠道内部代号
            for word in ("CosyVoice", "cosyvoice", "MiniMax", "minimax"):
                self.assertNotIn(word, v["name"] + v["desc"])

    def test_legacy_state_rows_gain_provider(self):
        st = {"voices": [{"id": _MALE_SYS, "name": "我改过的昵称"}], "avatars": []}
        media._ensure_system_voices(st)
        row = next(v for v in st["voices"] if v["id"] == _MALE_SYS)
        self.assertEqual("minimax", row["provider"])
        self.assertEqual("我改过的昵称", row["name"])   # 用户改过的昵称不被覆盖


class TestPreferredStateOrder(unittest.TestCase):
    def _state(self):
        return {
            "avatars": [{"id": "avatar:a", "name": "形象 1", "kind": "免训练数字人"}],
            "voices": [dict(v) for v in media.SYSTEM_VOICES]
                       + [{"id": "voice:voices:深夜电台女1.WAV", "name": "深夜电台女1",
                           "kind": "默认音色", "gender": "female"}],
        }

    def _first(self, dashscope_ready: bool, minimax_ready: bool) -> dict:
        ready = {"dashscope": dashscope_ready, "minimax": minimax_ready}
        with patch.object(media, "cloud_key_ready", side_effect=lambda p: ready[p]):
            return media.preferred_state(self._state())["voices"][0]

    def test_dashscope_first_when_minimax_unavailable(self):
        first = self._first(dashscope_ready=True, minimax_ready=False)
        self.assertEqual("dashscope", first["provider"])

    def test_dashscope_first_when_both_ready(self):
        first = self._first(dashscope_ready=True, minimax_ready=True)
        self.assertEqual("dashscope", first["provider"])
        self.assertEqual("male", first["gender"])   # 形象性别一致优先

    def test_minimax_kept_when_dashscope_not_configured(self):
        first = self._first(dashscope_ready=False, minimax_ready=True)
        self.assertEqual("minimax", first["provider"])
        self.assertIn("声音库", first["kind"])

    def test_no_key_at_all_keeps_historical_order(self):
        first = self._first(dashscope_ready=False, minimax_ready=False)
        self.assertEqual("minimax", first["provider"])


class TestSchedulerChannelRoute(unittest.TestCase):
    def test_voice_channel_for_system_voices(self):
        self.assertEqual(("dashscope", "longanyang", "cosyvoice-v3-flash"),
                         scheduler._voice_channel(_DS_MALE))
        self.assertEqual("minimax", scheduler._voice_channel(_MALE_SYS)[0])

    def test_upload_voice_follows_dashscope_key(self):
        # 上传/复刻音色：配置页没指定渠道时默认百炼（走百炼声音复刻），
        # 音色标识留空（它不是系统音色名）；百炼没 Key 时维持历史链路。
        with _KeyStore():
            with patch.object(media, "cloud_key_ready", return_value=True):
                self.assertEqual(("dashscope", "", ""),
                                 scheduler._voice_channel("voice:voices:性感女1.WAV"))
            with patch.object(media, "cloud_key_ready", return_value=False):
                self.assertEqual(("", "", ""),
                                 scheduler._voice_channel("voice:voices:性感女1.WAV"))

    def test_dashscope_voice_routes_to_dashscope(self):
        with patch.object(media, "cloud_key_ready", return_value=True):
            route = scheduler._tts_route({"voice_id": _DS_FEMALE})
        self.assertEqual("dashscope", route.get("provider"))
        self.assertEqual("cloud", route.get("manual_override"))

    def test_upload_voice_routes_to_dashscope(self):
        with _KeyStore():
            with patch.object(media, "cloud_key_ready", return_value=True):
                route = scheduler._tts_route({"voice_id": "voice:voices:性感女1.WAV"})
        self.assertEqual("dashscope", route.get("provider"))
        # 音色标识必须为空，adapter 才会走 voice-enrollment 复刻而不是直传
        self.assertEqual("", scheduler._voice_provider_id("voice:voices:性感女1.WAV"))

    def test_dashscope_voice_without_key_does_not_fall_into_minimax(self):
        # 百炼没 Key 时不能把百炼音色名投给 MiniMax（那是无效音色）
        with _KeyStore():
            keyring.save_api_key("minimax", "sk-minimax")
            keyring.save_service(keyring.SVC_CLONE_TTS, provider="minimax")
            with patch.object(media, "cloud_key_ready",
                              side_effect=lambda p: p == "minimax"):
                route = scheduler._tts_route({"voice_id": _DS_FEMALE})
        self.assertEqual({}, route)

    def test_minimax_voice_keeps_legacy_route(self):
        with _KeyStore():
            keyring.save_api_key("minimax", "sk-minimax")
            keyring.save_service(keyring.SVC_CLONE_TTS, provider="minimax")
            with patch.object(media, "cloud_key_ready",
                              side_effect=lambda p: p == "minimax"):
                route = scheduler._tts_route({"voice_id": _MALE_SYS})
        self.assertEqual("minimax", route.get("provider"))

    def test_minimax_voice_route_unchanged(self):
        # 历史行为：服务槽未指定 minimax 且无 Key、百炼也没 Key → 空字典
        with _KeyStore():
            with patch.dict(os.environ, {"AIV_MINIMAX_KEY": ""}), \
                    patch.object(media, "cloud_key_ready", return_value=False):
                route = scheduler._tts_route({"voice_id": _MALE_SYS})
        self.assertEqual({}, route)

    def test_minimax_voice_fails_explicitly_when_channel_unavailable(self):
        # 选了 MiniMax 音色但该渠道不可用 → 显式报错，绝不偷偷换百炼音色
        with _KeyStore():
            with patch.dict(os.environ, {"AIV_MINIMAX_KEY": ""}), \
                    patch.object(media, "cloud_key_ready",
                                 side_effect=lambda p: p == "dashscope"):
                route = scheduler._tts_route({"voice_id": _MALE_SYS})
                err = scheduler._voice_channel_error(_MALE_SYS)
                female_err = scheduler._voice_channel_error("sys:female-yujie")
        self.assertEqual({}, route)                    # 不改路由去糊过去
        self.assertEqual("VOICE_CHANNEL_UNAVAILABLE", err["code"])
        self.assertIn("精英青年", err["message"])      # 报的是音色名，不是 id
        self.assertIn("百炼", err["message"])
        self.assertIn("MiniMax Key", err["message"])
        self.assertIn("知性御姐", female_err["message"])

    def test_no_channel_error_for_dashscope_or_upload_voice(self):
        # 渠道自洽的音色不该被判失败
        with _KeyStore():
            with patch.dict(os.environ, {"AIV_MINIMAX_KEY": ""}), \
                    patch.object(media, "cloud_key_ready",
                                 side_effect=lambda p: p == "dashscope"):
                self.assertIsNone(scheduler._voice_channel_error(_DS_MALE))
                self.assertIsNone(scheduler._voice_channel_error("voice:voices:性感女1.WAV"))

    def test_both_channels_unavailable_keeps_original(self):
        # 两边都没有 Key 属于「还没配置」：交给既有 preflight，不在这里判失败
        with _KeyStore():
            with patch.dict(os.environ, {"AIV_MINIMAX_KEY": ""}), \
                    patch.object(media, "cloud_key_ready", return_value=False):
                route = scheduler._tts_route({"voice_id": _MALE_SYS})
                err = scheduler._voice_channel_error(_MALE_SYS)
        self.assertEqual({}, route)
        self.assertIsNone(err)

    def test_upload_voice_follows_configured_clone_channel(self):
        # 上传音色跟随配置页的复刻渠道：显式切 MiniMax 且可用 → MiniMax
        with _KeyStore():
            keyring.save_api_key("minimax", "sk-minimax")
            keyring.save_service(keyring.SVC_CLONE_TTS, provider="minimax")
            with patch.object(media, "cloud_key_ready", return_value=True):
                channel = scheduler._voice_channel("voice:voices:性感女1.WAV")
                route = scheduler._tts_route(
                    {"voice_id": "voice:voices:性感女1.WAV"})
        self.assertEqual(("minimax", "", ""), channel)
        self.assertEqual("minimax", route.get("provider"))

    def test_env_only_minimax_key_defaults_to_dashscope(self):
        # `.env` 里有 MiniMax Key 不算「选了 MiniMax」：百炼为主，默认走百炼
        with _KeyStore():
            with patch.dict(os.environ, {"AIV_MINIMAX_KEY": "sk-env-minimax"}), \
                    patch.object(media, "cloud_key_ready", return_value=True):
                self.assertEqual(("dashscope", "", ""),
                                 scheduler._voice_channel("voice:voices:性感女1.WAV"))
                self.assertEqual(("dashscope", "", ""), scheduler._voice_channel(""))
                self.assertEqual("dashscope",
                                 scheduler._tts_route({}).get("provider"))
                self.assertEqual("dashscope", scheduler._tts_route(
                    {"voice_id": "voice:voices:性感女1.WAV"}).get("provider"))

    def test_env_only_minimax_key_without_dashscope_keeps_minimax(self):
        # 百炼没配、只有 MiniMax 凭证：存量老客户机不能被断掉
        with _KeyStore():
            with patch.dict(os.environ, {"AIV_MINIMAX_KEY": "sk-env-minimax"}), \
                    patch.object(media, "cloud_key_ready",
                                 side_effect=lambda p: p == "minimax"):
                self.assertEqual(("minimax", "", ""),
                                 scheduler._voice_channel("voice:voices:性感女1.WAV"))
                self.assertEqual("minimax", scheduler._tts_route(
                    {"voice_id": "voice:voices:性感女1.WAV"}).get("provider"))

    def test_minimax_sys_voice_needs_explicit_selection(self):
        # MiniMax 音色要「配置页显式选 MiniMax + 有 Key」才算可用，否则显式报错
        with _KeyStore():
            with patch.dict(os.environ, {"AIV_MINIMAX_KEY": "sk-env-minimax"}), \
                    patch.object(media, "cloud_key_ready", return_value=True):
                err = scheduler._voice_channel_error(_MALE_SYS)
                route = scheduler._tts_route({"voice_id": _MALE_SYS})
        self.assertEqual({}, route)
        self.assertEqual("VOICE_CHANNEL_UNAVAILABLE", err["code"])


class TestDashscopeSystemVoice(unittest.TestCase):
    def test_is_minimax_ignores_dashscope_voice(self):
        params = {"tts_model": "MiniMax", "tts_voice_provider": "dashscope"}
        self.assertFalse(cloud_tts._is_minimax({}, params))
        self.assertFalse(local_tts._is_minimax(params))
        # 未标注渠道时行为不变
        self.assertTrue(cloud_tts._is_minimax({}, {"tts_model": "MiniMax"}))

    def test_tts_synthesize_passes_voice_through(self):
        wav = _wav_bytes()
        seen = {}

        def fake_post_json(path, payload, key, timeout=180, extra=None):
            seen.update(payload)
            return {"output": {"audio": {"data": base64.b64encode(wav).decode()}}}

        out = TMP / "sys_voice.wav"
        with patch.object(ds, "post_json", side_effect=fake_post_json):
            r = ds.tts_synthesize("你好", _DS_MALE, str(out), "sk-test",
                                  voice_override="longanyang",
                                  model_override="cosyvoice-v3-flash")
        self.assertEqual("cosyvoice-v3-flash", seen["model"])
        self.assertEqual("longanyang", seen["input"]["voice"])
        self.assertEqual("longanyang", r["voice"])
        self.assertGreater(r["bytes"], 0)

    def test_run_system_voice_skips_clone(self):
        wav = _wav_bytes()
        ctx = {
            "job_id": "t", "stage": "tts", "artifacts_dir": str(TMP / "art"),
            "params": {"voice_id": _DS_MALE, "tts_voice_id": "longanyang",
                       "tts_voice_provider": "dashscope",
                       "tts_voice_model": "cosyvoice-v3-flash",
                       "tts_model": "MiniMax", "rewritten_text": "测试配音文本"},
        }
        fake = {"output": {"audio": {"data": base64.b64encode(wav).decode()}}}
        with patch.object(ds, "api_key", return_value="sk-test"), \
                patch.object(ds, "post_json", return_value=fake), \
                patch.object(ds, "enroll_voice",
                             side_effect=AssertionError("系统音色不应走声音复刻")):
            art = cloud_tts.run(ctx)
        self.assertIsNone(art.error)
        self.assertEqual("dashscope", art.provider)
        self.assertEqual("longanyang", art.payload["cloud_voice"])
        self.assertIn("cosyvoice-v3-flash", art.payload["engine"])
        self.assertFalse(art.payload["voice_clone_supported"])
        self.assertTrue(art.payload["system_voice"])


class TestUploadVoiceClone(unittest.TestCase):
    def test_upload_voice_uses_clone_branch(self):
        """上传音色标了百炼渠道后仍必须走声音复刻，不能被当成系统音色名直传。"""
        ctx = {
            "job_id": "t", "stage": "tts", "artifacts_dir": str(TMP / "art2"),
            "params": {"voice_id": "voice:voices:性感女1.WAV", "tts_voice_id": "",
                       "tts_voice_provider": "dashscope", "tts_voice_model": "",
                       "tts_model": "MiniMax", "rewritten_text": "测试配音文本"},
        }
        clone_result = {"model": "cosyvoice-v3-flash", "voice": "aiv-cloned-1",
                        "voice_clone": True, "cached": True,
                        "clone_info": {"source": "性感女1.WAV", "extended": False},
                        "bytes": 4800, "duration": 0.2}
        with patch.object(ds, "api_key", return_value="sk-test"), \
                patch.object(ds, "tts_clone", return_value=clone_result) as cloned, \
                patch.object(ds, "tts_synthesize",
                             side_effect=AssertionError("上传音色不应直传系统音色")):
            art = cloud_tts.run(ctx)
        self.assertIsNone(art.error)
        cloned.assert_called_once()
        self.assertTrue(art.payload["voice_clone_supported"])
        self.assertIn("复刻", art.payload["engine"])


class TestVoiceChannelFailurePath(unittest.TestCase):
    """调度器层：渠道不可用时在**调用云端之前**失败，不烧一次注定失败的请求。"""

    def test_tts_fails_before_execute(self):
        conn = db.init(path=":memory:")
        conn.execute(
            """INSERT INTO projects(id, title, source_text, voice_id, rewritten_text,
                                    created_at, updated_at)
               VALUES (?,?,?,?,?,?,?)""",
            ("p1", "测试项目", "原始文案", _MALE_SYS, "改写文案",
             "2026-01-01", "2026-01-01"))
        conn.commit()
        calls = []

        def emit(_e):
            pass

        def executor(_ctx, decision):
            calls.append(decision["stage"])
            out = Path(tempfile.mkdtemp(prefix="vc_")) / f"{decision['stage']}.out"
            out.write_text("ok", encoding="utf-8")
            return {"files": {decision["stage"]: str(out)},
                    "metadata": {"stage": decision["stage"]},
                    "payload": {"v": 1}}

        with _KeyStore():
            with patch.dict(os.environ, {"AIV_MINIMAX_KEY": ""}), \
                    patch.object(media, "cloud_key_ready",
                                 side_effect=lambda p: p == "dashscope"):
                s = scheduler.Scheduler(conn, emit=emit, executor=executor,
                                        sleep=lambda _: None, key_configured=True)
                s.run_project("p1", mode="normal")
                for _ in range(200):
                    rows = conn.execute(
                        "SELECT state FROM jobs").fetchall()
                    if rows and all(r["state"] in ("succeeded", "failed")
                                    for r in rows):
                        break
                    time.sleep(0.01)

        rows = {r["stage"]: dict(r) for r in conn.execute(
            "SELECT stage, state, error_code FROM jobs").fetchall()}
        self.assertNotIn("tts", calls)          # 云端一次都没被调用
        self.assertEqual("failed", rows["tts"]["state"])
        self.assertEqual("VOICE_CHANNEL_UNAVAILABLE", rows["tts"]["error_code"])
        self.assertEqual("failed", rows["avatar"]["state"])   # 下游联动失败


def _tts_ok() -> dict:
    """伪造一次成功的 tts 产物（不落真音频，只为跑通成功分支）。"""
    p = Path(tempfile.mkdtemp(prefix="fb_tts-")) / "tts.wav"
    p.write_text("x", encoding="utf-8")
    return {"files": {"wav": str(p)}, "metadata": {"stage": "tts"},
            "payload": {"v": 1}}


class TestInsufficientBalanceFailover(unittest.TestCase):
    """运行时欠费：先告知用户原因，再自动换另一家同性别音色重跑一次。"""

    def _run(self, tts_side_effect):
        conn = db.init(path=":memory:")
        conn.execute(
            """INSERT INTO projects(id, title, source_text, voice_id, rewritten_text,
                                    created_at, updated_at)
               VALUES (?,?,?,?,?,?,?)""",
            ("p1", "测试项目", "原始文案", _MALE_SYS, "改写文案",
             "2026-01-01", "2026-01-01"))
        conn.commit()
        calls, events = [], []

        def emit(e):
            events.append(e)

        def executor(ctx, decision):
            stage = decision["stage"]
            if stage == "tts":
                calls.append((decision.get("provider"),
                              dict(ctx.get("params") or {})))
                return tts_side_effect(len(calls), decision)
            out = Path(tempfile.mkdtemp(prefix="fb_")) / f"{stage}.out"
            out.write_text("ok", encoding="utf-8")
            return {"files": {stage: str(out)}, "metadata": {"stage": stage},
                    "payload": {"v": 1}}

        with _KeyStore():
            keyring.save_api_key("minimax", "sk-minimax")
            keyring.save_service(keyring.SVC_CLONE_TTS, provider="minimax")
            keyring.save_api_key("dashscope", "sk-ds")
            with patch.object(media, "cloud_key_ready", return_value=True):
                s = scheduler.Scheduler(conn, emit=emit, executor=executor,
                                        sleep=lambda _: None, key_configured=True)
                s.run_project("p1", mode="normal")
                for _ in range(200):
                    rows = conn.execute("SELECT state FROM jobs").fetchall()
                    if rows and all(r["state"] in ("succeeded", "failed")
                                    for r in rows):
                        break
                    time.sleep(0.01)
                jobs = {r["stage"]: dict(r) for r in conn.execute(
                    """SELECT stage, state, error_code, error_message, provider,
                              result_json FROM jobs""").fetchall()}
        return calls, events, jobs

    def test_switches_to_dashscope_on_minimax_1008(self):
        def side(i, decision):
            if i == 1:
                raise scheduler.AdapterError(
                    "CLOUD_UNAVAILABLE",
                    "MiniMax 返回 status_code=1008 insufficient balance", True)
            return _tts_ok()

        calls, events, jobs = self._run(side)
        self.assertEqual("minimax", calls[0][0])
        self.assertEqual("dashscope", calls[1][0])
        self.assertEqual(_DS_MALE, calls[1][1]["voice_id"])       # 同性别的百炼音色
        self.assertEqual("longanyang", calls[1][1]["tts_voice_id"])
        notices = [str(e.get("message") or "") for e in events
                   if e.get("stage") == "tts" and "欠费" in str(e.get("message") or "")]
        self.assertTrue(notices)
        self.assertIn("百炼", notices[0])
        self.assertIn("清朗男声", notices[0])
        tts = jobs["tts"]
        self.assertEqual("succeeded", tts["state"])
        self.assertEqual("dashscope", tts["provider"])
        out = json.loads(tts["result_json"])
        self.assertEqual(_MALE_SYS, out["payload"]["voice_fallback_from"])
        self.assertEqual(_DS_MALE, out["payload"]["voice_fallback_to"])
        self.assertEqual("insufficient_balance", out["payload"]["fallback_reason"])

    def test_switched_attempt_failing_again_stops_after_one_switch(self):
        def side(i, decision):
            if i == 1:
                raise scheduler.AdapterError(
                    "CLOUD_UNAVAILABLE", "status_code=1008 insufficient balance", True)
            raise scheduler.AdapterError(
                "CLOUD_UNAVAILABLE", 'HTTP 403 {"code":"Arrearage"}', True)

        calls, _events, jobs = self._run(side)
        self.assertLessEqual(len(calls), 2)          # 最多切换一次
        self.assertEqual(["minimax", "dashscope"], [c[0] for c in calls])
        tts = jobs["tts"]
        self.assertEqual("failed", tts["state"])
        self.assertEqual("PROVIDER_INSUFFICIENT_BALANCE", tts["error_code"])
        self.assertIn("欠费", str(tts["error_message"] or ""))

    def test_non_insufficient_error_does_not_switch(self):
        def side(i, decision):
            raise scheduler.AdapterError(
                "CLOUD_UNAVAILABLE", "MiniMax 请求超时", True)

        calls, _events, jobs = self._run(side)
        self.assertEqual({"minimax"}, {c[0] for c in calls})
        self.assertEqual(_MALE_SYS, calls[-1][1]["voice_id"])
        self.assertEqual("failed", jobs["tts"]["state"])
        self.assertEqual("CLOUD_UNAVAILABLE", jobs["tts"]["error_code"])


class TestFailoverTarget(unittest.TestCase):
    def test_target_voice_by_gender_in_both_directions(self):
        with _KeyStore():
            keyring.save_api_key("minimax", "sk-minimax")
            keyring.save_service(keyring.SVC_CLONE_TTS, provider="minimax")
            with patch.object(media, "cloud_key_ready", return_value=True):
                self.assertEqual(_DS_MALE,
                                 scheduler._failover_target_voice(_MALE_SYS))
                self.assertEqual(_DS_FEMALE,
                                 scheduler._failover_target_voice("sys:female-yujie"))
                back = scheduler._failover_target_voice(_DS_MALE)
                self.assertEqual("minimax", scheduler._voice_channel(back)[0])
                self.assertEqual("male", scheduler._system_voice_gender(back))
                # 上传/复刻音色不做替换（换渠道要重新复刻样本）
                self.assertEqual("", scheduler._failover_target_voice(
                    "voice:voices:性感女1.WAV"))

    def test_no_target_when_other_channel_unusable(self):
        with _KeyStore():
            with patch.object(media, "cloud_key_ready",
                              side_effect=lambda p: p == "minimax"):
                # 百炼没配 Key → MiniMax 音色没有可切换的目标渠道
                self.assertEqual("", scheduler._failover_target_voice(_MALE_SYS))


class TestOverrideVoiceDrivesChannel(unittest.TestCase):
    """本次运行 override 的音色要同时决定渠道、适配器与 jobs.provider。"""

    def test_override_voice_uses_dashscope_cloud_adapter(self):
        conn = db.init(path=":memory:")
        conn.execute(
            """INSERT INTO projects(id, title, source_text, voice_id, rewritten_text,
                                    created_at, updated_at)
               VALUES (?,?,?,?,?,?,?)""",
            ("p1", "测试项目", "原始文案", "", "改写文案",   # 项目本身没选音色
             "2026-01-01", "2026-01-01"))
        conn.commit()
        seen = []

        def executor(ctx, decision):
            stage = decision["stage"]
            if stage == "tts":
                seen.append((dict(decision), dict(ctx.get("params") or {})))
                p = Path(tempfile.mkdtemp(prefix="ov_")) / "tts.wav"
                p.write_text("x", encoding="utf-8")
                return {"files": {"wav": str(p)}, "metadata": {"stage": "tts"},
                        "payload": {"v": 1}}
            out = Path(tempfile.mkdtemp(prefix="ov_")) / f"{stage}.out"
            out.write_text("ok", encoding="utf-8")
            return {"files": {stage: str(out)}, "metadata": {"stage": stage},
                    "payload": {"v": 1}}

        with _KeyStore():
            keyring.save_api_key("dashscope", "sk-ds")
            with patch.object(media, "cloud_key_ready", return_value=True), \
                    patch.object(media, "avatar_gender_map",
                                 return_value=[{"id": "av-1", "name": "测试人物",
                                                "gender": "unknown"}]):
                s = scheduler.Scheduler(conn, emit=lambda _e: None,
                                        executor=executor, sleep=lambda _: None,
                                        key_configured=True)
                # 与 app/routers/jobs.py 一致：RunIn.params 挂在 scheduler 上
                s.params_override = {"voice_id": _DS_FEMALE}
                s.run_project("p1", mode="normal")
                for _ in range(200):
                    rows = conn.execute("SELECT state FROM jobs").fetchall()
                    if rows and all(r["state"] in ("succeeded", "failed")
                                    for r in rows):
                        break
                    time.sleep(0.01)
                row = conn.execute(
                    "SELECT provider, state FROM jobs WHERE stage='tts'").fetchone()
        self.assertEqual(1, len(seen))
        decision, params = seen[0]
        # 三者一致：adapter 走云、provider 是百炼、参数带百炼音色
        self.assertEqual("adapters.cloud.tts", decision.get("impl"))
        self.assertEqual("dashscope", decision.get("provider"))
        self.assertEqual("dashscope", row["provider"])
        self.assertEqual(_DS_FEMALE, params["voice_id"])
        self.assertEqual("longanhuan_v3", params["tts_voice_id"])
        self.assertEqual("dashscope", params["tts_voice_provider"])


class TestNoSilentLocalFallback(unittest.TestCase):
    """云端 TTS 报错不许静默降级到本地 edge-tts；只有没配 Key 才可用本地。"""

    def test_cloud_error_fails_without_local_edge(self):
        ctx = {"job_id": "t", "stage": "tts", "artifacts_dir": str(TMP / "art3"),
               "params": {"voice_id": "voice:voices:性感女1.WAV",
                          "rewritten_text": "测试配音文本"}}
        with patch.object(ds, "api_key", return_value="sk-test"), \
                patch.object(ds, "tts_clone",
                             side_effect=ds.CloudError("HTTP 500 boom")), \
                patch.object(local_tts, "run",
                             side_effect=AssertionError("云端失败不得静默降级")):
            art = cloud_tts.run(ctx)
        self.assertIsNotNone(art.error)
        self.assertEqual("CLOUD_UNAVAILABLE", art.error.code)
        self.assertIn("未做任何本机降级", art.error.message)
        self.assertEqual("cloud", art.profile_source)

    def test_no_cloud_key_still_uses_local_edge(self):
        ctx = {"job_id": "t", "stage": "tts", "artifacts_dir": str(TMP / "art4"),
               "params": {"rewritten_text": "测试配音文本"}}
        fake = types.SimpleNamespace(profile_source="local", provider="local",
                                     payload={"engine_source": "local",
                                              "voice_applied": "zh-CN-YunxiNeural"})
        with patch.object(ds, "api_key", return_value=""), \
                patch.object(local_tts, "run", return_value=fake) as local_run:
            art = cloud_tts.run(ctx)
        local_run.assert_called_once()
        self.assertEqual("local", art.profile_source)
        self.assertEqual("local", art.payload["engine_source"])
        self.assertTrue(art.payload["cloud_fallback"])


class TestAvatarGender(unittest.TestCase):
    """形象性别：按名称推断 + 用户显式设置优先。"""

    def test_infer_by_name(self):
        self.assertEqual("male", media._infer_avatar_gender("成哥坐姿HD"))
        self.assertEqual("male", media._infer_avatar_gender("商务男士口播"))
        self.assertEqual("female", media._infer_avatar_gender("正面女性口播"))
        self.assertEqual("female", media._infer_avatar_gender("元气小姐姐"))
        self.assertEqual("unknown", media._infer_avatar_gender("商务园区人物"))
        self.assertEqual("unknown", media._infer_avatar_gender(""))

    def test_ensure_fills_and_keeps_user_setting(self):
        st = {"avatars": [
            {"id": "a1", "name": "成哥坐姿HD"},                       # 老数据无性别
            {"id": "a2", "name": "成哥坐姿", "gender": "female",       # 用户显式改成女性
             "gender_source": "user"},
            {"id": "a3", "name": "正面女性口播"},
        ]}
        media._ensure_avatar_gender(st)
        self.assertEqual("male", st["avatars"][0]["gender"])
        self.assertEqual("inferred", st["avatars"][0]["gender_source"])
        self.assertEqual("female", st["avatars"][1]["gender"])   # 名称推断不覆盖用户
        self.assertEqual("user", st["avatars"][1]["gender_source"])
        self.assertEqual("female", st["avatars"][2]["gender"])


class TestAvatarVoiceGenderMismatch(unittest.TestCase):
    """形象性别与音色性别冲突要在生成前拦下，任一方 unknown 不拦。"""

    def _rows(self, gender: str):
        return [{"id": "av-1", "name": "成哥坐姿HD", "gender": gender}]

    def test_male_avatar_with_female_voice_fails(self):
        with patch.object(media, "avatar_gender_map", return_value=self._rows("male")):
            err = scheduler._avatar_voice_gender_error(
                {"avatar_id": "av-1"}, {"voice_id": _DS_FEMALE})
        self.assertEqual("VOICE_AVATAR_GENDER_MISMATCH", err["code"])
        self.assertIn("成哥坐姿HD", err["message"])
        self.assertIn("男性", err["message"])
        self.assertIn("元气女声", err["message"])
        self.assertIn("男声", err["message"])

    def test_female_avatar_with_male_voice_fails(self):
        with patch.object(media, "avatar_gender_map",
                          return_value=self._rows("female")):
            err = scheduler._avatar_voice_gender_error(
                {"avatar_id": "av-1"}, {"voice_id": _MALE_SYS})
        self.assertEqual("VOICE_AVATAR_GENDER_MISMATCH", err["code"])
        self.assertIn("女声", err["message"])

    def test_unknown_or_same_gender_passes(self):
        cases = [
            (self._rows("unknown"), _DS_FEMALE),      # 形象性别未知
            (self._rows("male"), "voice:voices:x.wav"),  # 上传音色没有性别
            (self._rows("male"), _MALE_SYS),          # 同性别放行
            (self._rows("female"), _DS_FEMALE),
        ]
        for rows, voice in cases:
            with patch.object(media, "avatar_gender_map", return_value=rows):
                self.assertIsNone(scheduler._avatar_voice_gender_error(
                    {"avatar_id": "av-1"}, {"voice_id": voice}), msg=str(rows))

    def test_tts_stage_fails_before_execute(self):
        conn = db.init(path=":memory:")
        conn.execute(
            """INSERT INTO projects(id, title, source_text, voice_id, rewritten_text,
                                    avatar_id, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            ("p1", "测试项目", "原始文案", _DS_FEMALE, "改写文案", "av-1",
             "2026-01-01", "2026-01-01"))
        conn.commit()
        calls = []

        def executor(ctx, decision):
            stage = decision["stage"]
            if stage == "tts":
                calls.append(stage)
            out = Path(tempfile.mkdtemp(prefix="gd_")) / f"{stage}.out"
            out.write_text("ok", encoding="utf-8")
            return {"files": {stage: str(out)}, "metadata": {"stage": stage},
                    "payload": {"v": 1}}

        with _KeyStore():
            keyring.save_api_key("dashscope", "sk-ds")
            with patch.object(media, "cloud_key_ready", return_value=True), \
                    patch.object(media, "avatar_gender_map",
                                 return_value=self._rows("male")):
                s = scheduler.Scheduler(conn, emit=lambda _e: None,
                                        executor=executor, sleep=lambda _: None,
                                        key_configured=True)
                s.run_project("p1", mode="normal")
                for _ in range(200):
                    rows = conn.execute("SELECT state FROM jobs").fetchall()
                    if rows and all(r["state"] in ("succeeded", "failed")
                                    for r in rows):
                        break
                    time.sleep(0.01)
                tts = {r["stage"]: dict(r) for r in conn.execute(
                    "SELECT stage, state, error_code FROM jobs").fetchall()}["tts"]
        self.assertNotIn("tts", calls)            # 云端一次都没被调用
        self.assertEqual("failed", tts["state"])
        self.assertEqual("VOICE_AVATAR_GENDER_MISMATCH", tts["error_code"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
