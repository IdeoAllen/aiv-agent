# ADR-0006 真实 ASR / TTS 首次跑通（2026-11-25）

## 状态

**已实测跑通**。用户要求「先跑一次真实 ASR 和 TTS 试试」：`adapters/local/asr.py` 与 `tts.py` 从 `NOT_IMPLEMENTED` stub 换成真实实现，实测脚本 `scripts/try_real_asr_tts.py` 跑通完整链路，产物已落盘。

## 一、本机资产勘察（纠正旧结论）

| 项 | 实测 | 旧文档记录 |
|---|---|---|
| ffmpeg | 8.1.2-full_build，编译带 `--enable-whisper` | — |
| whisper.cpp 模型 | `~/.cache/hyperframes/whisper/models/ggml-small.bin` **487MB** + `ggml-small.en.bin` | 「实际只有 tiny 72 MiB」→ **不成立** |
| faster-whisper 模型 | HF 缓存已有 `Systran/faster-whisper-tiny / small / medium` 三档 | 未记录 |
| 引擎环境 | `%LOCALAPPDATA%/hermes/hermes-agent/venv`（Python **3.11.15**）：`faster_whisper 1.2.1`、`ctranslate2 4.8.2`、`edge_tts 7.3.1`、`torch` | 未记录 |
| 主后端环境 | Python 3.13.12，只有 FastAPI/uvicorn 依赖 | — |
| 真实音频样本 | `app/static_media/voice_samples/成哥音频.m4a`（18.67s 真人中文口播） | — |

**结论：零安装、零新包、零付费即可跑真实链路。**

## 二、引擎选型：为什么不用 ffmpeg whisper 滤镜

最初路径是 ffmpeg 的 whisper 滤镜（零安装、离线）。实测 **Windows 下 3 种写法全部失败**：

1. `model=C\:/...` 经 Git Bash 被 MSYS 路径转换搅成 `C\;C:\Program Files\...`；
2. 改用 Python `subprocess(list)` 绕开 shell 后，`model='C:/...'`（单引号）仍被 ffmpeg 滤镜层按冒号切开；
3. `model=C\:/...`（反斜杠转义）同样报 `No option name near '/Users/...'`。

**改用 faster-whisper 的 Python API**：模型已缓存、CTranslate2 int8 量化、无滤镜字符串、无盘符转义，实测比滤镜路径更稳更快。ffmpeg whisper 滤镜保留为「客户机没有 Python 环境」时的兜底选项（未实现，属二期）。

## 三、分层设计（不屎山 / 不重复造轮子）

```
主后端 Python 3.13（干净 FastAPI 环境）
  └─ adapters/local/engines.py        引擎探测 + subprocess 调用 + 环境变量覆盖
       └─ workers/asr_worker.py       在 3.11 venv 里跑 faster-whisper
       └─ workers/tts_worker.py       在 3.11 venv 里跑 edge-tts + ffmpeg 转 wav
  └─ adapters/local/asr.py / tts.py   组装 ctx → 适配 Artifacts 契约
```

- 全部用 `subprocess(list)`，不经过 shell，规避 Windows 路径/滤镜转义。
- `HF_HUB_OFFLINE=1` **强制离线**：模型缺失时明确报错，绝不悄悄联网下载（极小成本）。
- 环境变量：`AIV_ENGINE_PYTHON` / `AIV_ASR_MODEL` / `AIV_TTS_VOICE` / `AIV_FFMPEG`，客户机可换自己的环境。
- 引擎探测结果进程内缓存；找不到依赖时给出可读指引，**不自动 pip install**。

## 四、契约变更（唯一一处，向后兼容）

`Artifacts` 增加**尾字段** `payload: dict = field(default_factory=dict)`，`artifacts.schema.json` 同步增加 optional `payload`。

- 原因：真实链路必须把识别文本传给下游；`example_runner` 早已用 `payload.source_text` 形态，调度器 `_backfill_project` 也按它回填项目字段。
- 兼容：尾字段 + 默认值 → **10 个既有 stub 的关键字调用零改动**，实测 9 个 stub + schema 自检全部通过。
- ASR 返回 `payload.source_text`；TTS 返回 `payload.voice_id / duration / engine`。
- `provider=None`、`usage_units=0` 不变（本地不计量）。

## 五、输出质量处理

- `initial_prompt` 引导 whisper 输出**简体中文**（实测生效，否则原生输出繁体）。
- 标点归一：Unicode 小标点（`﹐ ﹑ ﹒ ﹖ ﹔ ﹕`）→ 标准中文标点；中文之间残留的半角逗号 → `，`（不误伤数字/英文中的逗号）。
- **SRT 与 `payload.source_text` 走同一套归一**，保证字幕与文案一致。
- 简繁转换优先用本机已装的 `zhconv` / `opencc`；没有就保留 whisper 原文，**不手写易错字表**。
- 已知局限：`small` 档对专有名词有误识（实测把某英文名/职称识别成「Saturn Race 的国外国务博助」）。可 `AIV_ASR_MODEL=medium` 提精度（模型已缓存），代价是耗时上升；一期按「有效极小成本」保持 `small`。

## 六、实测数据（2026-11-25 12:17，脚本 `try_real_asr_tts.py`）

输入：`成哥音频.m4a` 18.67s 真人中文口播；产物 `data/artifacts/real_try/`。

| 环节 | 结果 |
|---|---|
| ASR | `faster-whisper/small` · CPU int8 · **强制离线**；18.62s 音频 → 1 段 / 89 字；含模型加载 **4.51s**（首次冷启动 5.76s） |
| 识别文本 | 「普通的人也能靠AI在30天内狂赚270万美元，这不是什么科幻剧情，而是一个叫做Saturn Race的国外国务博助，真实干出来的事情。更关键的是他们用的方法90%的人都能够照搬。」 |
| SRT | `00:00:01,140 --> 00:00:16,140`，与文本一致 |
| TTS | `edge-tts` · `zh-CN-YunxiNeural`（免费在线，需联网）；89 字 → **1.27s** 合成（首次 2.95s） |
| 音频产物 | `tts.wav` 16.85s / 24kHz 单声道 / 789KB；`tts.mp3` 101KB |
| 全链路 | **7.71s**（首次 9.59s，含模型冷加载） |
| 成本 | **¥0**（ASR 本机离线 0 + TTS 免费 0） |

## 七、回归验收

| 项 | 结果 |
|---|---|
| 单元测试 `unittest discover tests/unit` | 全绿（24 项） |
| HTTP/WS 冒烟（隔离临时数据目录） | **23/23 PASSED** |
| 契约自检 | schema JSON 合法、`payload` 默认 `{}`、9 个 stub 调用零改动 |
| 实测脚本 | exit 0，5 个产物文件齐全 |
| 前端 / 后端接口 | **未改动**（无需重新构建） |

## 八、边界与下一步

**本次未做**（避免擅自扩大范围）：

- **未接入调度器 `normal` 模式**：`default_executor` 仍抛 stub 错误，其余 6 个 stage（rewrite/title/avatar/editor/cover/publisher）仍是 stub。真实 adapter 目前由脚本直接调用；要「在五步向导里点一下就真实出片」，需一并实现其余环节或设计分段真实/示意混合模式。
- 未接云 API 兜底、未做 medium 档精度对比、未做 SRT 分句优化。
- 前端零改动；离线示例（`mode=example`）行为完全不变。

**清理**：探测阶段临时目录 `data/artifacts/_engine_probe/` 已删除，只保留 `real_try/` 正式产物。
