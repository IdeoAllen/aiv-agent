"""M1 契约自检：JSON schema 合法性 + 端口类型契约 + stub 零改动兼容 + resolve 新旧签名。

运行：python -m unittest discover -s tests/unit -v
不依赖 pytest / 不联网 / 不发任何请求。
"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

CONTRACTS = os.path.join(ROOT, "adapters", "contracts")


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class TestSchemas(unittest.TestCase):
    def test_all_json_valid(self):
        for name in ("capability.json", "artifacts.schema.json",
                     "node_ports.schema.json", "graph.schema.json"):
            with self.subTest(schema=name):
                obj = load_json(os.path.join(CONTRACTS, name))
                self.assertIsInstance(obj, dict)

    def test_capability_v2_per_node(self):
        cap = load_json(os.path.join(CONTRACTS, "capability.json"))
        self.assertEqual(cap["version"], "2.0")
        self.assertEqual(cap["profile"]["granularity"], "per_node")
        self.assertEqual(cap["profile"]["ui_exposure"], "node_panel_visible")
        # 6 个 adapter 键保留
        self.assertEqual(set(cap["adapters"]),
                         {"asr", "rewrite", "tts", "avatar", "editor", "publisher"})
        # quota 停用
        quota = [c for c in cap["preflight_checks"] if c["id"] == "quota_sufficient"][0]
        self.assertFalse(quota["enabled"])
        # preflight 不再用 stage
        for c in cap["preflight_checks"]:
            self.assertNotIn("stage", c)
            self.assertIn("node_type", c)
        # node_types 覆盖 8 预置
        self.assertEqual(len(cap["node_types"]["preset"]), 8)

    def test_ports_contract(self):
        s = load_json(os.path.join(CONTRACTS, "node_ports.schema.json"))
        types = set(s["definitions"]["PortType"]["enum"])
        self.assertEqual(types, {"text", "srt", "json", "audio", "video",
                                 "image", "url", "any"})
        self.assertEqual(len(s["edgePalette"]), 18)
        self.assertEqual(len(s["portTypeColors"]), len(types))

    def test_graph_schema_required(self):
        s = load_json(os.path.join(CONTRACTS, "graph.schema.json"))
        self.assertEqual(s["properties"]["schema_version"]["const"], "1.0")
        self.assertIn("nodes", s["required"])
        self.assertIn("edges", s["required"])
        self.assertIn("meta", s["required"])

    def test_artifacts_enum_extended(self):
        s = load_json(os.path.join(CONTRACTS, "artifacts.schema.json"))
        self.assertEqual(set(s["properties"]["profile_source"]["enum"]),
                         {"local", "cloud", "builtin", "example"})
        # 新增字段都不是 required（保证 stub 零改动）
        for f in ("graph_id", "node_id", "port", "outputs", "output_hash"):
            self.assertIn(f, s["properties"])
            self.assertNotIn(f, s["required"])
        self.assertNotIn("STAGES", s)


class TestModelCompat(unittest.TestCase):
    """验证 10 个既有 run(ctx) stub 的关键字调用方式仍然成立。"""

    def test_old_stub_call_shape(self):
        from adapters.contracts.model import Artifacts, Metadata, Error
        a = Artifacts(job_id="j1", profile_source="local",
                      metadata=Metadata(stage="asr"),
                      error=Error(code="NOT_IMPLEMENTED", retryable=False))
        self.assertEqual(a.job_id, "j1")
        self.assertEqual(a.metadata.stage, "asr")
        # 新增字段默认值
        self.assertEqual(a.graph_id, "")
        self.assertEqual(a.node_id, "")
        self.assertEqual(a.port, "")
        self.assertEqual(a.outputs, {})
        self.assertEqual(a.output_hash, "")
        d = a.to_dict()
        self.assertIn("outputs", d)

    def test_all_10_stubs_import_and_run(self):
        mods = []
        for side, names in (("local", ["asr", "rewrite", "tts", "avatar", "editor", "publisher"]),
                            ("cloud", ["asr", "rewrite", "tts", "avatar"])):
            for n in names:
                mods.append((side, n))
        self.assertEqual(len(mods), 10)
        import importlib
        for side, n in mods:
            with self.subTest(module=f"adapters.{side}.{n}"):
                m = importlib.import_module(f"adapters.{side}.{n}")
                out = m.run({"job_id": "j1", "adapter": n})
                self.assertEqual(out.job_id, "j1")
                # stub 必须仍返回 NOT_IMPLEMENTED，不发请求
                self.assertIsNotNone(out.error)
                self.assertEqual(out.error.code, "NOT_IMPLEMENTED")

    def test_no_STAGES_symbol(self):
        import adapters.contracts.model as model
        self.assertFalse(hasattr(model, "STAGES"))


class TestRegistry(unittest.TestCase):
    def setUp(self):
        from adapters.registry import MachineProfile
        self.strong = MachineProfile(gpu="nvidia", vram_gb=8, model_files_ok=True,
                                     ffmpeg_ok=True, ollama_ok=True, rvc_ok=True)
        self.weak = MachineProfile()

    def test_old_signature_unchanged(self):
        from adapters.registry import resolve
        r = resolve("asr", self.strong)
        self.assertEqual(r["profile"], "local")
        self.assertEqual(r["action"], "run")
        self.assertIsNone(r["node_id"])

    def test_weak_machine_goes_cloud(self):
        from adapters.registry import resolve
        r = resolve("rewrite", self.weak, provider="dashscope")
        self.assertEqual(r["profile"], "cloud")
        self.assertEqual(r["provider"], "dashscope")

    def test_editor_force_local(self):
        from adapters.registry import resolve
        r = resolve("editor", self.weak)
        self.assertEqual(r["profile"], "local")

    def test_node_ctx_passthrough(self):
        from adapters.registry import resolve
        r = resolve("asr", self.strong, node_id="n3", graph_id="g1")
        self.assertEqual(r["node_id"], "n3")
        self.assertEqual(r["graph_id"], "g1")

    def test_resolve_by_node_preset(self):
        from adapters.registry import resolve_by_node, iter_node_types, load_capability
        cap = load_capability()
        expected = (len(cap["node_types"]["preset"])
                    + len(cap["node_types"]["extensible"]))
        self.assertEqual(len(iter_node_types()), expected)
        self.assertEqual(len(cap["node_types"]["preset"]), 8)
        r = resolve_by_node("process.asr", self.strong, node_id="n2", graph_id="g1")
        self.assertEqual(r["impl"], "adapters.local.asr")
        self.assertEqual(r["node_id"], "n2")

    def test_resolve_by_node_force_local(self):
        from adapters.registry import resolve_by_node
        r = resolve_by_node("process.editor", self.weak)
        self.assertEqual(r["profile"], "local")
        self.assertEqual(r["impl"], "adapters.local.editor")

    def test_resolve_by_node_example(self):
        from adapters.registry import resolve_by_node
        r = resolve_by_node("example.replay", self.weak)
        self.assertEqual(r["profile"], "example")
        self.assertEqual(r["impl"], "adapters.builtin.example")


if __name__ == "__main__":
    unittest.main(verbosity=2)
