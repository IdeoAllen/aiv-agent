# -*- coding: utf-8 -*-
"""ADR-0075 A/B 对照：用备份的「改动前」tts.py 跑同一音色映射，
证明修前 = 男声 YunyangNeural，修后 = 女声 XiaoxiaoNeural。
只读，不改任何文件。"""
import importlib.util, sys
from pathlib import Path

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")
OLD = next((ROOT / r"工程底座").glob("ADR0075音色修复备份_*/dev_adapters/tts.py"))
NEW = ROOT / r"ai-video-agent\adapters\local\tts.py"
print("OLD backup:", OLD.name, "->", OLD.parent.parent.name)

sys.path.insert(0, str(ROOT / "ai-video-agent"))


def extract_mapping(path: Path):
    """只取 _edge_voice_for 的函数体做映射，避免 import 整包副作用。"""
    src = path.read_text(encoding="utf-8")
    start = src.index("def _edge_voice_for(")
    end = src.index("\ndef _failed(", start)
    ns = {"_voice_label": lambda vid: __import__("pathlib").Path(
        str(vid or "").split(":")[-1]).stem or str(vid or "").split(":")[-1]}
    exec(compile(src[start:end], str(path), "exec"), ns)
    return ns["_edge_voice_for"]


old_f = extract_mapping(OLD)
new_f = extract_mapping(NEW)
V = "voice:voices:新闻播音女-成熟.mp3"
o, n = old_f(V), new_f(V)
print("BEFORE (改动前):", o, "-> Male" if o == "zh-CN-YunyangNeural" else "?")
print("AFTER  (改动后):", n, "-> Female" if n == "zh-CN-XiaoxiaoNeural" else "?")
print("FIXED:", o == "zh-CN-YunyangNeural" and n == "zh-CN-XiaoxiaoNeural")
