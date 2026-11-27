"""Artifacts 数据类 —— 线性流水线版 v1.2（回归 1.0 设计）。

对应 contracts/artifacts.schema.json。
变更依据：docs/DECISIONS/ADR-0002-线性流水线定版与画布废止.md
- 恢复 STAGES 固定八元组（对齐 4.0 workflow 与 1.0 §3.3 八步数据流）。
- 删除画布版五个定位/分发字段（graph_id/node_id/port/outputs/output_hash）。
- Artifacts 回归「单 job 单 stage 的产物」，最终由 editor/cover/publisher
  阶段汇成四文件终态。

兼容性硬约束：字段顺序与默认值保持不变，
adapters/local|cloud 下 10 个既有 run(ctx)->Artifacts stub 零改动。
"""
from dataclasses import dataclass, field, asdict
from typing import Optional

RESOLUTION = "1080x1920"
PROFILE_SOURCES = ("local", "cloud", "example")

# 八步线性流水线（抖音链接为输入不算 stage）
# title → 走 rewrite 实现（mode=title）；cover → 走 editor 实现（mode=cover）
STAGES = ("asr", "rewrite", "title", "tts", "avatar", "editor", "cover", "publisher")

# stage → adapter 实现映射（6 adapter）
STAGE_ADAPTER = {
    "asr": "asr",
    "rewrite": "rewrite",
    "title": "rewrite",      # mode=title，共用 prompts/title.md
    "tts": "tts",
    "avatar": "avatar",
    "editor": "editor",
    "cover": "editor",       # mode=cover，Pillow 渲染
    "publisher": "publisher",
}

# 已接入真实推理的 adapter（ADR-0007/0008/0009）。唯一数据源：
# resolver 据此优先 local、preflight 只对真实 stage 生效、default_executor
# 只对这些环节加载真实 adapter。
# ADR-0013/0015：本地优先 + 自带可商用权重，云与 4.0 均为可选增强。
# - asr     ：4.0 在线 → 代理其 ASR+带时间轴字幕；离线 → faster-whisper（真本地）
# - rewrite ：本地 LLM（Ollama / OpenAI 兼容本地服务 / 随包 GGUF）→ 云 Key 可选增强
# - tts     ：4.0 在线 → IndexTTS2 声音克隆；离线 → **本机 SAPI 中文语音（零网络）**
# - avatar  ：4.0 在线 → 免训练数字人引擎；离线 → 形象视频+配音 ffmpeg 合成（明确降级）
# - editor  ：ffmpeg + libass + Pillow（本机确定性计算，非 AI 模型）
# - publisher：默认 dry_run 发布包；显式 auto_publish 才走 Playwright 真发（不承诺自动发布）
# 六 adapter 全部真实闭环，无一环节示意。
REAL_LOCAL_ADAPTERS = ("asr", "rewrite", "tts", "avatar", "editor", "publisher")

# 六态状态机（1.0 §3.4；派生态用标志位表达，不进六态）
JOB_STATES = ("not_started", "waiting_input", "queued", "generating",
              "succeeded", "failed")


@dataclass
class Files:
    wav: Optional[str] = None
    mp4: Optional[str] = None
    srt: Optional[str] = None
    png: Optional[str] = None


@dataclass
class Metadata:
    stage: str = ""
    voice_id: str = "default"
    resolution: str = RESOLUTION
    duration: float = 0.0
    sample_rate: int = 24000
    usage_units: float = 0.0        # 一期纯 BYOK 买断，恒为 0
    created_at: str = ""


@dataclass
class Error:
    code: str
    retryable: bool = True
    message: str = ""


@dataclass
class Artifacts:
    # —— 字段顺序与默认值保持不变（10 个 stub 用关键字调用）——
    job_id: str
    profile_source: str                 # local | cloud | example
    files: Files = field(default_factory=Files)
    metadata: Optional[Metadata] = None
    provider: Optional[str] = None      # local/example 时 None
    error: Optional[Error] = None
    # 真实推理链路的文本/结构化产物（ADR-0006）。与 example_runner 返回的
    # payload 同形态，供 scheduler._backfill_project 回填 source_text 等字段。
    # 尾字段 + 默认值：10 个既有 stub 的关键字调用零改动。
    payload: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)
