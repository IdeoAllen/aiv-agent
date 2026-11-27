"""离线示例执行器：复用 Scheduler，只替换 executor。

承诺（ADR-0001 §6.2）：示例画布是一张真实 8 节点图，按同一套
拓扑 / 就绪队列 / 六态 / ProgressEvent 跑一遍时间线，
从 sample_assets 回填 Artifacts.files，零 adapter 调用、零网络请求、零 Key。

实现：executor 不 importlib 任何 local/cloud stub，只按节点类型构造
示意产物；profile_source 恒为 'example'。
"""
from __future__ import annotations

import json
from typing import Any, Dict

from .. import config
from ..services import dag


SAMPLE = {
    "wav": "data/examples/sample_assets/demo.wav",
    "mp4": "data/examples/sample_assets/demo.mp4",
    "srt": "data/examples/sample_assets/demo.srt",
    "png": "data/examples/sample_assets/demo.png",
    "txt": "data/examples/sample_assets/demo.txt",
}

# 节点类型 → 输出端口示意内容（让参数面板/产物预览有真实可交互数据）
PORT_PAYLOAD = {
    "input.douyin":     {"media": {"url": "https://v.douyin.com/示例", "demo": True}},
    "process.asr":      {"transcript": "这是一段离线示例口播文案，用于演示节点画布，不是模型生成结果。",
                          "srt": "1\n00:00:00,000 --> 00:00:03,000\n这是一段离线示例口播文案\n"},
    "process.rewrite":  {"script": "【改写示例】保持原意、增强节奏、补充钩子——离线示意，不调用模型。"},
    "process.title":    {"titles": {"titles": ["AI 智能体怎么做爆款口播", "一条链接出片的秘密"],
                                     "topics": ["#AI", "#智能体", "#短视频"], "placeholder": True}},
    "process.tts":      {"voice": {"file": SAMPLE["wav"], "duration": 3.0}},
    "process.avatar":   {"clip": {"file": SAMPLE["mp4"], "resolution": "1080x1920"}},
    "process.editor":   {"final": {"file": SAMPLE["mp4"]}, "srt": {"file": SAMPLE["srt"]},
                          "png": {"file": SAMPLE["png"]}},
    "process.publisher":{"result": {"status": "示例：未真实发布", "url": ""}},
}


def example_payload(node_type: str) -> Dict[str, Any]:
    return PORT_PAYLOAD.get(node_type, {"out": {"demo": True, "node_type": node_type}})


def example_executor(ctx: dict, decision: Dict[str, Any],
                     node: dict) -> Dict[str, Any]:
    """返回 {port_id: artifacts_dict}，与 default_executor 同形状。

    绝不 importlib local/cloud stub，绝不发网络请求。
    """
    import hashlib
    defs = dag.load_node_defs()
    out_ports = [p["id"] for p in defs.get(node["node_type"], {})
                 .get("ports", {}).get("outputs", [])] or ["out"]
    payload = example_payload(node["node_type"])
    outputs: Dict[str, Any] = {}
    for port in out_ports:
        body = payload.get(port, payload.get("out", {"demo": True}))
        one = {
            "job_id": ctx.get("job_id", ""),
            "graph_id": ctx.get("graph_id", ""),
            "node_id": ctx.get("node_id", ""),
            "port": port,
            "profile_source": "example",
            "provider": None,
            "files": {k: None for k in ("wav", "mp4", "srt", "png")},
            "metadata": {
                "stage": node["node_type"], "node_type": node["node_type"],
                "voice_id": "default", "resolution": "1080x1920",
                "duration": 3.0, "sample_rate": 24000,
                "usage_units": 0.0, "created_at": "",
            },
            "outputs": {}, "error": None,
            "payload": body,
            "disclaimer": "本地示意素材、非模型生成结果",
        }
        # 按端口把示意素材回填到 files（产物预览有真实路径）
        if port in ("transcript", "script", "titles", "result", "out", "media"):
            one["files"]["srt"] = SAMPLE["txt"]
        if port in ("voice",):
            one["files"]["wav"] = SAMPLE["wav"]
        if port in ("clip", "final"):
            one["files"]["mp4"] = SAMPLE["mp4"]
        if port in ("png", "cover", "ref"):
            one["files"]["png"] = SAMPLE["png"]
        if port in ("srt",):
            one["files"]["srt"] = SAMPLE["srt"]
        raw = json.dumps(one, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), default=str)
        one["output_hash"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        outputs[port] = one
    return outputs


def build_example_scheduler(conn, *, emit=None, step_ms: int = None):
    """构造一个「注入了 example_executor」的 Scheduler，其余与普通运行完全一致。"""
    from .scheduler import Scheduler
    return Scheduler(
        conn, emit=emit, executor=example_executor,
        step_ms=config.EXAMPLE_STEP_MS if step_ms is None else step_ms,
    )
