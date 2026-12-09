"""ADR-0071 方向备忘：追加 README 索引 + 当日工作日志（字节级 UTF-8 追加，防中文污染）。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # 5.8爆款口播智能体/
DOCS = ROOT / "ai-video-agent" / "docs" / "DECISIONS"
MEM = ROOT / ".workbuddy" / "memory"

README_LINE = (
    "- ADR-0071 双版本算力方向（成哥 2026-12-01 定调：云端版=部署一套/体积尽量小/"
    "算力一家出/支持 Pad + 手机；本地版=随包本地大模型/包大/算力免费）——"
    "关键发现：capability.json 原生 local/cloud 双 profile + registry.resolve() 真实现，"
    "两版=同一份代码库两个发行态，不用做两套产品；如实标 editor/publisher 恒 cloud:false、"
    "发行包内无 .gguf 且 llama_cpp 未随包、与「火山优先」历史拍板冲突；"
    "待拍板 P1 一家选谁(建议百炼) / P2 发布环节 / P3 Key 来源；"
    "本轮仅定方向、落盘文档，未改任何产品代码\n"
)

LOG_BLOCK = """

## ADR-0071 双版本算力方向（成哥口述定调，仅定方向、未改产品代码）
- 方向：云端版 = 部署云端一套 + 体积尽量小 + 算力尽可能一家出 + 支持 Pad/手机；
  本地版 = 随包本地大模型 + 要安装 + 包大 + 算力免费（¥0/条）。
- 取证发现（关键）：`adapters/contracts/capability.json` v1.1 原生即双 profile
  （default=local / priority=local_first / decision_rule=detect.pass?local:cloud /
  granularity=per_adapter）；`adapters/registry.py::resolve()` 是**真实现**（resolver.py 调用、
  scheduler.py 落 profile_source/provider），非静态声明。→ 两个版本 = 同一份代码库的两个
  发行态，8-stage 契约 / capabilities.json / 六章 UI / 4.0 界面风格全复用，守住复刻红线。
- 现状真值：`adapters/cloud/{asr,rewrite,tts,avatar}.py` 四个全 NOT_IMPLEMENTED；
  唯一真接通 = llm_worker.py OpenAI 兼容直连（当前 dashscope/qwen-plus）。
  发行包内**无 .gguf、llama_cpp 未随包**，只有 faster_whisper/edge_tts/PIL；
  Qwen3-0.6B(397MB)/1.7B(1.1GB) 只是 prepare_portable_llm.py 候选清单未随包。
  现有包 2.8G → 本地版 +0.6B≈3.2G / +1.7B≈3.9G；云端纯 Web=0 安装，
  保留发布薄助手≈150~300MB。移动端 ADR-0070 已有 375/390/768 三视口 42 页响应式基础。
- 三条硬边界：① `editor`/`publisher` 契约恒 cloud:false（ffmpeg 纯 CPU 留客户机省云成本、
  浏览器登录态不能上云）→ 决定云端版体积下限；剪辑/封面是 CPU 像素运算不占 AI 算力账单。
  ② 抖音/视频号无个人开放上传 API，4.0 也是 headless=False + 扫码墙。
  ③ 「一家出算力」与 2026-11-28「火山优先、百炼兜底」历史拍板冲突，收敛须成哥点头。
- 待拍板：P1 一家选谁（建议阿里百炼：已生效/Key 已配/qwen-plus+CosyVoice+Paraformer
  一家覆盖/一个 Key 一份账单；火山亦可但 Key 未配、即梦按秒已否）；
  P2 发布（手动上传 / 本地薄助手）；P3 Key 来源（推论=厂商内置代付 + 限额防刷，请确认）。
- 与 5.8 本体关系：8765 单底座 / 双 UI 6 主题 / Electron / 4.0 界面风格**保持不动**；
  纯云 SaaS 是换产品形态不是复刻，两版作为发行 SKU / 独立产品线推进，不在 5.8 里改架构。
- 落盘：`docs/DECISIONS/ADR-0071-双版本算力方向.md` + 本日志 + README 索引。
  未改任何产品代码；三门禁与全站 83 项仍为上一轮全绿状态。
"""


def append(path: Path, text: str) -> None:
    assert path.exists(), f"missing: {path}"
    b = path.read_bytes()
    addition = text.encode("utf-8")
    # 保证以换行收尾，不破坏既有末尾
    if b and not b.endswith(b"\n"):
        b += b"\n"
    path.write_bytes(b + addition)
    back = path.read_bytes().decode("utf-8")
    assert text.strip()[:20] in back, "append verify failed"
    print(f"OK {path.relative_to(ROOT)} +{len(addition)}B")


def main() -> None:
    readme = DOCS / "README.md"
    assert readme.exists()
    rb = readme.read_bytes()
    if "ADR-0071" not in rb.decode("utf-8"):
        append(readme, README_LINE)
    else:
        print("SKIP README (ADR-0071 already indexed)")

    log = MEM / "2026-12-01.md"
    assert log.exists()
    lb = log.read_bytes().decode("utf-8")
    if "ADR-0071 双版本算力方向" not in lb:
        append(log, LOG_BLOCK)
    else:
        print("SKIP LOG (already recorded)")


if __name__ == "__main__":
    main()
