"""离线示例执行器（线性版，ADR-0002）。

逐 stage 回填 `data/examples/sample_assets/` 示意素材，构造示意 Artifacts；
零 adapter import、零网络、零 Key。所有产物标注「本地示意素材、非模型生成结果」。
example profile 短路：调度器在 mode=example 时跳过预检与缓存。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict

from .. import config

DISCLAIMER = "本地示意素材、非模型生成结果"


def _sample(name: str) -> Path:
    return config.SAMPLE_ASSETS_DIR / name


def placeholder_artifacts(stage: str) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """纯函数：按 stage 返回 (files, payload) 示意产物，无 sleep / 无 emit。

    两处共用、避免重复造轮子：
    - example 模式的 execute()（带节奏推进，离线回放可见）
    - normal 模式 default_executor 对「尚未接真实模型」环节的示意占位
    """
    sa = config.SAMPLE_ASSETS_DIR
    files: Dict[str, Any] = {}
    if stage == "asr":
        files["srt"] = str(_sample("demo.srt"))
        payload = {"source_text": _read_text(sa / "demo.txt")}
    elif stage == "rewrite":
        payload = {"rewritten_text": _read_text(sa / "demo.txt")}
    elif stage == "title":
        payload = {"titles": ["【示意标题】AI 一分钟帮你出爆款口播",
                              "【示意标题】实体老板的获客新玩法",
                              "【示意标题】不用出镜也能日更短视频"],
                   "topics": ["AI智能体", "实体获客", "短视频运营", "口播视频",
                              "降本增效", "AI工具", "一人公司", "数字化",
                              "内容营销", "自动剪辑"]}
    elif stage == "tts":
        files["wav"] = str(_sample("demo.wav"))
        payload = {"voice_id": "example", "duration": 12.0}
    elif stage == "avatar":
        files["mp4"] = str(_sample("demo.mp4"))
        payload = {"avatar_id": "example", "resolution": "1080x1920"}
    elif stage == "editor":
        files["mp4"] = str(_sample("demo.mp4"))
        files["srt"] = str(_sample("demo.srt"))
        payload = {"duration": 12.0, "resolution": "1080x1920"}
    elif stage == "cover":
        files["png"] = str(_sample("demo.png"))
        payload = {"template": "示意模板1"}
    elif stage == "publisher":
        payload = {"platforms": ["douyin", "kuaishou", "shipinhao", "xiaohongshu"],
                   "status": "待人工确认（示意）"}
    else:
        payload = {}
    return files, payload


def execute(*, ctx: Dict[str, Any], stage: str, project_id: str,
            step_ms: int, sleep: Callable[[float], None],
            emit: Callable[..., None]) -> Dict[str, Any]:
    """单个 stage 的离线示意执行：按节奏推进 generating 进度并回填示意产物。"""
    steps = {"asr": 4, "rewrite": 6, "title": 3, "tts": 5,
             "avatar": 8, "editor": 6, "cover": 3, "publisher": 2}.get(stage, 3)
    for i in range(1, steps + 1):
        sleep(step_ms / 1000.0)
        emit(state="generating", percent=round(i / steps * 100, 1))

    files, payload = placeholder_artifacts(stage)
    return {"files": files, "metadata": {"stage": stage, "disclaimer": DISCLAIMER,
                                         "example": True}, "payload": payload}


def _read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8")
    except Exception:
        return ""
