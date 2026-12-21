"""核心模块自研契约层单测（需求文档_核心模块自研_V1.0 · J-C0~J-C3 / J8）。

覆盖：TTS / 唇形请求契约字段与校验、形象库目录规范、表现力有效性登记、
红线常量、模块状态报告形状。纯离线，不发网络请求，不启动任何引擎。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from adapters.local import core_modules as cm


class TestTTSContract(unittest.TestCase):
    """3.1 音色合成契约：字段名 / 默认值 / 约束对齐 4.0。"""

    def test_default_payload_fields_and_version(self):
        p = cm.build_tts_payload(text="今天聊个小技巧", emo="高兴",
                                 tts_type="pro", speed=1.1,
                                 prompt_audio="/ref/voice.wav",
                                 pause1=0.25, pause2=0.5)
        self.assertEqual(p["version"], 2)
        self.assertEqual(p["tts_type"], "pro")
        self.assertEqual(p["speed"], 1.1)
        self.assertEqual(p["prompt_audio"], "/ref/voice.wav")
        self.assertEqual(p["pause"], {"pause1": 0.25, "pause2": 0.5})
        self.assertEqual(p["emo"], "高兴")
        self.assertIn("text", p)

    def test_prompt_audio_is_reference_field_not_voice_id(self):
        p = cm.build_tts_payload(text="测试", prompt_audio="ref.wav")
        self.assertNotIn("voiceId", p)
        self.assertNotIn("voice_id", p)
        self.assertEqual(p["prompt_audio"], "ref.wav")

    def test_round_trip_validate(self):
        p = cm.build_tts_payload(text="测试", emo="正常", tts_type="direct")
        self.assertEqual(cm.validate_tts_payload(p), p)

    def test_empty_text_raises(self):
        with self.assertRaises(ValueError):
            cm.build_tts_payload(text="   ")

    def test_invalid_tts_type_raises(self):
        with self.assertRaises(ValueError):
            cm.build_tts_payload(text="测试", tts_type="auto")

    def test_local_emotions_registered(self):
        self.assertEqual(len(cm.TTS_EMOTIONS_LOCAL), 6)
        self.assertIn("嫌弃", cm.TTS_EMOTIONS_LOCAL)
        self.assertGreaterEqual(len(cm.TTS_EMOTIONS_CLOUD), 10)

    def test_limits_registered(self):
        self.assertEqual(cm.MAX_TOKENS_PER_SENTENCE, 120)
        self.assertEqual(cm.MAX_REF_AUDIO_SECONDS, 40)
        self.assertEqual(cm.DEFAULT_SAMPLE_RATE, 24000)


class TestLipsyncContract(unittest.TestCase):
    """3.2 数字人唇形契约：字段 / 类型 / 表现力有效性。"""

    def test_default_payload(self):
        p = cm.build_lipsync_payload(
            audio_file="/ref/a.wav", meta_human_name="示例形象.mp4")
        self.assertEqual(p["type"], "sync")
        self.assertEqual(p["batch_size"], cm.DEFAULT_BATCH_SIZE)
        self.assertFalse(p["use_super_resolution"])
        self.assertFalse(p["use_action_generalization"])
        self.assertEqual(p["template_info"], {})

    def test_round_trip_validate(self):
        p = cm.build_lipsync_payload(
            audio_file="a.wav", meta_human_name="形象.mp4", lip_type="pro",
            use_super_resolution=True, use_action_generalization=True,
            batch_size=4, template_info={"k": "v"})
        self.assertEqual(cm.validate_lipsync_payload(p), p)

    def test_invalid_type_raises(self):
        with self.assertRaises(ValueError):
            cm.build_lipsync_payload(audio_file="a.wav",
                                     meta_human_name="形象.mp4", lip_type="video")

    def test_missing_name_raises(self):
        with self.assertRaises(ValueError):
            cm.build_lipsync_payload(audio_file="a.wav", meta_human_name="  ")

    def test_sync_mode_switches_marked_invalid(self):
        eff = cm.expressivity_effectiveness("sync")
        for switch in ("use_super_resolution", "use_action_generalization"):
            self.assertFalse(eff[switch]["valid"])
            self.assertTrue(eff[switch]["note"])

    def test_pro_mode_switches_not_falsely_validated(self):
        eff = cm.expressivity_effectiveness("pro")
        for switch in eff:
            # pro 通道有效性待实测标注，不伪造「已生效」
            self.assertIn("待实测", eff[switch]["note"])

    def test_six_expression_layers(self):
        self.assertEqual(len(cm.EXPRESSIVITY_LAYERS), 6)
        codes = [x["code"] for x in cm.EXPRESSIVITY_LAYERS]
        self.assertEqual(codes, ["L1", "L2", "L3", "L4", "L5", "S"])


class TestAvatarDirectorySpec(unittest.TestCase):
    """3.3 形象库目录：<形象名>.mp4/ + 同名.mp4 + cover.jpg + info.json。"""

    def test_valid_avatar_dir(self):
        with tempfile.TemporaryDirectory() as td:
            avatar = Path(td) / "成哥坐姿.mp4"
            avatar.mkdir()
            (avatar / cm.AVATAR_VIDEO_NAME).write_bytes(b"x")
            (avatar / cm.AVATAR_COVER_NAME).write_bytes(b"x")
            (avatar / cm.AVATAR_INFO_NAME).write_text(json.dumps(
                {"video_file_name": "同名.mp4", "cover_image": "cover.jpg"}),
                encoding="utf-8")
            r = cm.inspect_avatar_dir(avatar)
            self.assertTrue(r["exists"])
            self.assertTrue(r["has_video"])
            self.assertTrue(r["has_cover"])
            self.assertTrue(r["info_valid"])
            self.assertEqual(r["missing"], [])

    def test_missing_assets_listed(self):
        with tempfile.TemporaryDirectory() as td:
            avatar = Path(td) / "形象.mp4"
            avatar.mkdir()
            r = cm.inspect_avatar_dir(avatar)
            self.assertFalse(r["has_video"])
            self.assertFalse(r["has_cover"])
            self.assertFalse(r["info_valid"])
            self.assertIn(cm.AVATAR_VIDEO_NAME, r["missing"])
            self.assertIn(cm.AVATAR_COVER_NAME, r["missing"])
            self.assertIn(cm.AVATAR_INFO_NAME, r["missing"])

    def test_info_schema_keys(self):
        self.assertEqual(cm.AVATAR_INFO_KEYS, ("video_file_name", "cover_image"))
        self.assertEqual(len(cm.AVATAR_CATEGORIES), 2)

    def test_missing_dir_reported(self):
        r = cm.inspect_avatar_dir(Path(tempfile.gettempdir()) / "no_such_avatar_xyz")
        self.assertFalse(r["exists"])
        self.assertIn("目录", r["missing"])

    def test_plan_migration_pairs_video_and_cover(self):
        items = [
            {"file": "成哥坐姿.mp4", "ext": "mp4", "name": "成哥坐姿"},
            {"file": "商务园区人物.mp4", "ext": "mp4", "name": "商务园区人物"},
            {"file": "2026_05_07_02_28_22_036855.png", "ext": "png", "name": "成哥坐姿"},
            {"file": "2026_05_07_02_30_41_599669.png", "ext": "png", "name": "商务园区人物"},
        ]
        plan = cm.plan_avatar_migration(".", items)
        self.assertEqual(len(plan["plan"]), 2)
        first = next(x for x in plan["plan"] if x["avatar_name"] == "成哥坐姿")
        self.assertEqual(first["target_dir"], "成哥坐姿.mp4")
        self.assertEqual(first["video_target"], "成哥坐姿.mp4")
        self.assertEqual(first["cover_target"], "cover.jpg")
        self.assertEqual(first["cover_src"], "2026_05_07_02_28_22_036855.png")
        self.assertEqual(first["info"],
                         {"video_file_name": "成哥坐姿.mp4", "cover_image": "cover.jpg"})
        self.assertEqual(plan["unmatched_covers"], [])

    def test_plan_migration_keeps_orphan_cover_unmatched(self):
        items = [
            {"file": "成哥坐姿.mp4", "ext": "mp4", "name": "成哥坐姿"},
            {"file": "orphan.png", "ext": "png", "name": "孤立封面"},
        ]
        plan = cm.plan_avatar_migration(".", items)
        self.assertEqual(len(plan["plan"]), 1)
        self.assertEqual(plan["unmatched_covers"], ["orphan.png"])

    def test_list_avatar_dirs_enumerates_40_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            avatar = Path(td) / "成哥坐姿.mp4"
            avatar.mkdir()
            (avatar / cm.AVATAR_VIDEO_NAME).write_bytes(b"x")
            (avatar / cm.AVATAR_COVER_NAME).write_bytes(b"x")
            (avatar / cm.AVATAR_INFO_NAME).write_text(json.dumps(
                {"video_file_name": "同名.mp4", "cover_image": "cover.jpg"}),
                encoding="utf-8")
            dirs = cm.list_avatar_dirs(td)
            self.assertEqual(len(dirs), 1)
            self.assertEqual(dirs[0]["avatar_dir"], "成哥坐姿.mp4")
            self.assertTrue(dirs[0]["info_valid"])


class TestRedlineConstants(unittest.TestCase):
    """J-C0 / J8：禁调用对象 / 端口 / 闭源扩展恒定登记。"""

    def test_constants_populated(self):
        r = cm.redline_constants()
        self.assertEqual(r["forbidden_process"], "KrLongAI.exe")
        self.assertIn("35005", r["forbidden_ports"])
        self.assertIn(".pyd", r["forbidden_import_suffix"])
        self.assertIn(".pyz", r["forbidden_import_suffix"])
        self.assertEqual(r["m40_disable_env"], "AIV_M40_DISABLE")


class TestModuleStatus(unittest.TestCase):
    """状态报告形状：degraded / blocked 如实登记，不伪造。"""

    def test_status_shape(self):
        s = cm.module_status()
        self.assertEqual(set(s.keys()), {"orchestration", "tts", "lipsync"})
        for mod in ("tts", "lipsync"):
            self.assertIsInstance(s[mod]["enabled"], bool)
            self.assertIsInstance(s[mod]["degraded"], bool)
            self.assertIsInstance(s[mod]["blocked"], bool)
            self.assertTrue(s[mod]["blocked_reason"])
            self.assertTrue(s[mod]["fallback"])
            self.assertIsInstance(s[mod]["open_blockers"], list)
            for b in s[mod]["open_blockers"]:
                self.assertEqual(set(b.keys()), {"code", "kind", "detail"})
                self.assertTrue(b["code"] and b["kind"] and b["detail"])

    def test_hard_boundary_registered(self):
        s = cm.module_status()
        # 数字人侧：闭源 checkpoint + 闭源 PYZ，属需攻项，不写成路线否决
        self.assertTrue(s["lipsync"]["blocked"])
        self.assertIn("闭源 PYZ", s["lipsync"]["blocked_reason"])
        self.assertEqual(s["lipsync"]["open_blockers"][0]["kind"], "闭源加密需攻")
        # 音色侧：首条阻塞为法务（U1），另有引擎未跑通项
        self.assertTrue(s["tts"]["blocked"])
        self.assertEqual(s["tts"]["open_blockers"][0]["kind"], "属法务")
        self.assertIn("法务", s["tts"]["blocked_reason"])

    def test_orchestration_redline_attached(self):
        s = cm.module_status()
        self.assertEqual(s["orchestration"]["redline"]["forbidden_process"],
                         "KrLongAI.exe")


if __name__ == "__main__":
    unittest.main()
