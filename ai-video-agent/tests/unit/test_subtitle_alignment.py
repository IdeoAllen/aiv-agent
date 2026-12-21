"""成片字幕来源与时间轴单测（纯离线，不发网络请求、不跑 ffmpeg 成片）。

背景（容器实测）：「成片 23.5 秒、文案 131 字，`editor/subs.ass` 只有 2 条
字幕」，因为字幕取自原始素材的 ASR 文本、而云 ASR 没返回时间轴。本文件锁定
修复后的口径：

- 字幕文字必须来自 TTS 那一份配音文案，逐字一致、条数覆盖全文；
- 时间轴优先用云端词级时间戳，拿不到才按字数占比铺满 [0, 音频时长]；
- 首条从 0 开始、末条落在音频结尾、条目之间不重叠；
- ASR 没有时间轴（或只覆盖开头）时不得作为字幕源；
- TTS 阶段自己产出 SRT，并把时长纠正为音频真实时长（不再出现 44739）。
"""
from __future__ import annotations

import base64
import io
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="aiv-subtitle-"))

from adapters.cloud import _dashscope as ds  # noqa: E402
from adapters.cloud import tts as cloud_tts  # noqa: E402
from adapters.local import editor  # noqa: E402
from adapters.local import m40  # noqa: E402
from adapters.local import tts as local_tts  # noqa: E402
from adapters.local import tts_clone  # noqa: E402

# 131 字的配音文案（与容器里那条成片同量级）
TEXT_131 = (
    "很多人做短视频，一开始就错了。你以为要靠才华，其实靠的是选题。"
    "选题不对，再努力也是白费，因为没人关心你想说什么。"
    "先想清楚你要讲给谁听，再决定怎么讲、讲多长。"
    "记住一句话：内容不是自嗨，是替观众解决一个具体的问题。"
    "你把这句话想透了，播放量自然会慢慢起来，剩下的只是重复和坚持。"
)
DURATION = 23.52


def _wav_file(path: Path, seconds: float, rate: int = 8000) -> Path:
    """写一段真实可读的 WAV（静音），让 audio_duration / 时长纠正有据可依。"""
    frames = int(rate * seconds)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * frames)
    return path


def _wav_data_uri(seconds: float = 3.0, rate: int = 24000) -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _word_times(text: str, total: float) -> list:
    """把文案切成逐字词条 + 毫秒时间轴（百炼 begin_time/end_time 形状）。"""
    step = total * 1000.0 / max(1, len(text))
    rows = []
    for i, ch in enumerate(text):
        rows.append({"text": ch, "punctuation": "",
                     "begin_time": int(i * step), "end_time": int((i + 1) * step)})
    return rows


class TestEstimateSrt(unittest.TestCase):
    """没有时间戳时的兜底：按标点切条 + 按字数铺满整段音频。"""

    def test_covers_whole_text_with_in_range_non_overlapping_times(self):
        out = TMP / "est" / "subs.srt"
        out.parent.mkdir(parents=True, exist_ok=True)
        self.assertTrue(editor.align_srt(TEXT_131, DURATION, str(out)))
        events = editor._read_srt_events(str(out))
        # 131 字必须是 5~8 条的量级，绝不能只有开头 2 条
        self.assertGreaterEqual(len(events), 5)
        self.assertLessEqual(len(events), 10)
        # 每条文本拼起来等于文案（观众看到的字 = 配音说的话）
        self.assertEqual(TEXT_131, "".join(c for _s, _e, c in events))
        # 首条从 0 开始，末条落在音频结尾
        self.assertAlmostEqual(0.0, events[0][0], places=2)
        self.assertAlmostEqual(DURATION, events[-1][1], places=2)
        # 每条都落在 [0, 时长] 内，且严格不重叠
        last_end = -1.0
        for start, end, _c in events:
            self.assertGreaterEqual(start, 0.0)
            self.assertLessEqual(end, DURATION + 1e-6)
            self.assertGreater(end, start)
            self.assertGreaterEqual(start, last_end)
            last_end = end


class TestWordTimestamps(unittest.TestCase):
    """云端给了词级时间轴时，时间轴必须用真的，而不是按字数猜。"""

    def test_align_uses_real_word_times(self):
        words = _word_times(TEXT_131, DURATION)
        out = TMP / "align"
        path, source = editor.write_tts_srt(TEXT_131, DURATION, out, words=words)
        self.assertEqual("tts-align", source)
        self.assertTrue(path.endswith("tts_align.srt"))
        events = editor._read_srt_events(path)
        self.assertGreaterEqual(len(events), 5)
        self.assertEqual(TEXT_131, "".join(c for _s, _e, c in events))
        # 每条起止都落在某个词的毫秒边界上（= 来自音频时间轴，不是均分估算）
        step = DURATION / len(TEXT_131)
        for start, end, _c in events:
            self.assertAlmostEqual(round(start / step) * step, start, places=2)
            self.assertAlmostEqual(round(end / step) * step, end, places=2)

    def test_falls_back_to_estimate_without_times(self):
        words = [{"text": ch, "punctuation": ""} for ch in TEXT_131]  # 没有时间
        path, source = editor.write_tts_srt(TEXT_131, DURATION, TMP / "noalign",
                                            words=words)
        self.assertEqual("tts-estimate", source)
        self.assertTrue(path.endswith("tts_estimate.srt"))

    def test_partial_word_times_rejected(self):
        # 时间戳只覆盖前 3 秒 → 不能当字幕源（后半段会没字幕）
        words = _word_times(TEXT_131[:20], 3.0)
        path, source = editor.write_tts_srt(TEXT_131, DURATION, TMP / "partial",
                                            words=words)
        self.assertEqual("tts-estimate", source)
        self.assertEqual(TEXT_131, "".join(
            c for _s, _e, c in editor._read_srt_events(path)))


class TestSrtUsable(unittest.TestCase):
    def test_two_blocks_covering_only_head_rejected(self):
        p = TMP / "asr_bad.srt"
        p.write_bytes(
            "1\n00:00:00,480 --> 00:00:03,600\n第一句话\n\n"
            "2\n00:00:04,040 --> 00:00:07,400\n第二句话\n".encode("utf-8"))
        self.assertFalse(editor._srt_usable(str(p), DURATION))

    def test_zero_length_blocks_rejected(self):
        p = TMP / "asr_zero.srt"
        p.write_bytes("1\n00:00:00,000 --> 00:00:00,000\n没时间轴\n".encode("utf-8"))
        self.assertFalse(editor._srt_usable(str(p), DURATION))

    def test_full_coverage_accepted(self):
        p = TMP / "asr_ok.srt"
        p.write_bytes("1\n00:00:00,000 --> 00:00:23,500\n整段有字\n".encode("utf-8"))
        self.assertTrue(editor._srt_usable(str(p), DURATION))


class TestChooseSrtPriority(unittest.TestCase):
    """字幕源优先级：手改 > TTS 产出 > ASR（无时间轴不认）> 按文案估算。"""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="aiv-choose-", dir=TMP))
        self.wav = str(_wav_file(self.dir / "tts.wav", DURATION, rate=8000))
        self.asr_bad = self.dir / "asr.srt"
        # 坏情况：ASR 只有开头 2 条、最大结束 7.4 秒（容器里的实测形状）
        self.asr_bad.write_bytes(
            "1\n00:00:00,480 --> 00:00:03,600\n很多人\n\n"
            "2\n00:00:04,040 --> 00:00:07,400\n做短视频\n".encode("utf-8"))

    def test_asr_without_timeline_not_used_as_source(self):
        srt, source = editor._choose_srt(
            {"params": {"spoken_text": TEXT_131},
             "inputs": {"asr": {"srt": str(self.asr_bad)}}},
            self.wav, self.dir)
        self.assertEqual("tts-estimate", source)      # 不是 "asr"
        events = editor._read_srt_events(srt)
        self.assertGreaterEqual(len(events), 5)
        self.assertEqual(TEXT_131, "".join(c for _s, _e, c in events))

    def test_tts_srt_wins_over_asr(self):
        tts_dir = self.dir / "tts"
        path, source = editor.write_tts_srt(
            TEXT_131, DURATION, tts_dir, words=_word_times(TEXT_131, DURATION))
        self.assertEqual("tts-align", source)
        srt, used = editor._choose_srt(
            {"params": {"spoken_text": TEXT_131},
             "inputs": {"tts": {"srt": path},
                        "asr": {"srt": str(self.asr_bad)}}},
            self.wav, self.dir)
        self.assertEqual(("tts-align", path), (used, srt))

    def test_asr_used_only_when_no_tts_text(self):
        good = self.dir / "asr_good.srt"
        good.write_bytes("1\n00:00:00,000 --> 00:00:23,000\n整段有字\n".encode("utf-8"))
        srt, source = editor._choose_srt(
            {"params": {}, "inputs": {"asr": {"srt": str(good)}}},
            self.wav, self.dir)
        self.assertEqual("asr", source)
        self.assertEqual(str(good), srt)

    def test_step4_edited_text_wins(self):
        srt, source = editor._choose_srt(
            {"params": {"spoken_text": TEXT_131,
                        "subtitle_text": "用户手改的字幕全文"}},
            self.wav, self.dir)
        self.assertEqual("step4-generated", source)
        self.assertIn("用户手改的字幕全文", Path(srt).read_text(encoding="utf-8"))

    def test_subtitle_off_returns_none(self):
        srt, source = editor._choose_srt(
            {"params": {"spoken_text": TEXT_131, "subtitle_on": False}},
            self.wav, self.dir)
        self.assertEqual(("", "none"), (srt, source))


class TestCloudTtsEmitsSrt(unittest.TestCase):
    """TTS 阶段自己产出 SRT：有词级时间戳用 align，没有则 estimate。"""

    def _ctx(self, out_dir: Path) -> dict:
        return {"job_id": "t", "stage": "tts", "artifacts_dir": str(out_dir),
                "params": {"voice_id": "sys:dashscope:longanyang",
                           "tts_voice_provider": "dashscope",
                           "tts_voice_id": "longanyang",
                           "text": TEXT_131}}

    def test_writes_aligned_srt_with_word_times(self):
        audio = _wav_data_uri(3.0)
        resp = {"output": {"audio": {"data": audio},
                           "words": _word_times(TEXT_131, 3.0)}}
        out = TMP / "cloud_align"
        with patch.object(ds, "api_key", return_value="sk-test"), \
                patch.object(ds, "post_json", return_value=resp) as post:
            art = cloud_tts.run(self._ctx(out))
        self.assertIsNone(art.error)
        self.assertTrue(str(art.files.srt).endswith("tts_align.srt"))
        self.assertEqual("tts-align", art.payload["subtitle_source"])
        self.assertTrue(art.payload["word_timestamps"])
        # 时长用音频真实时长（3 秒），不是响应里别的东西
        self.assertAlmostEqual(3.0, art.payload["duration"], places=2)
        self.assertEqual(TEXT_131, "".join(
            c for _s, _e, c in editor._read_srt_events(str(art.files.srt))))
        # 请求里确实打开了词级时间戳
        body = post.call_args[0][1]
        self.assertTrue((body.get("parameters") or {}).get("word_timestamp_enabled"))

    def test_param_rejection_retries_without_flag(self):
        calls = []

        def fake_post(path, payload, key, timeout=0, extra=None):
            calls.append(payload)
            if len(calls) == 1:
                raise ds.CloudError('HTTP 400: {"code":"InvalidParameter","message":"x"}')
            return {"output": {"audio": {"data": _wav_data_uri(3.0)}}}

        out = TMP / "cloud_est"
        with patch.object(ds, "api_key", return_value="sk-test"), \
                patch.object(ds, "post_json", side_effect=fake_post):
            art = cloud_tts.run(self._ctx(out))
        self.assertIsNone(art.error)                 # 配音不因字幕增强失败
        self.assertEqual(2, len(calls))
        self.assertNotIn("parameters", calls[1])     # 第二次去掉可选参数
        self.assertEqual("tts-estimate", art.payload["subtitle_source"])
        self.assertFalse(art.payload["word_timestamps"])

    def test_other_cloud_error_not_swallowed(self):
        with patch.object(ds, "api_key", return_value="sk-test"), \
                patch.object(ds, "post_json",
                             side_effect=ds.CloudError("HTTP 403: Arrearage")):
            art = cloud_tts.run(self._ctx(TMP / "cloud_fail"))
        self.assertIsNotNone(art.error)
        self.assertEqual("CLOUD_UNAVAILABLE", art.error.code)


class TestLocalTtsDurationFromAudio(unittest.TestCase):
    """引擎回报的 duration 可能是错量级（实测 44739），一律以音频真实时长为准。"""

    def test_payload_duration_is_real_audio_length(self):
        out = TMP / "local_dur"

        def fake_engine(**kw):
            _wav_file(Path(kw["out_wav"]), 3.0, rate=8000)
            return {"duration": 44739, "voice": "zh-CN-YunxiNeural",
                    "engine": "sapi-local", "text_chars": len(kw["text"])}

        with patch.object(tts_clone, "enabled", return_value=False), \
                patch.object(m40, "ensure_running", return_value=False), \
                patch.object(local_tts.engines, "tts", side_effect=fake_engine):
            art = local_tts.run({"job_id": "t", "stage": "tts",
                                 "artifacts_dir": str(out),
                                 "params": {"text": TEXT_131, "tts_model": ""}})
        self.assertIsNone(art.error)
        self.assertAlmostEqual(3.0, art.payload["duration"], places=2)
        self.assertAlmostEqual(3.0, art.metadata.duration, places=2)
        # 顺手产出与文案逐字一致的字幕
        self.assertEqual("tts-estimate", art.payload["subtitle_source"])
        self.assertEqual(TEXT_131, "".join(
            c for _s, _e, c in editor._read_srt_events(str(art.files.srt))))


if __name__ == "__main__":
    unittest.main(verbosity=2)
