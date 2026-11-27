# 口播智能体 4.0（本地版）

抖音对标链接 → 提取文案 → 改写原创 → 标题话题 → 配音字幕 → 数字人底片 → 字幕剪辑 → 封面 → 发布单。
全流程本机运行，除抖音链接解析外不联网。

## 启动

1. 先启动本机模型（文本整理/改写用）：
   `D:\Models\llm\启动Ollama.bat`
2. 双击 `启动.bat`，或执行：
   ```
   "C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe" app.py
   ```
3. 浏览器打开 http://127.0.0.1:8765 （`?step=1..5` 可直达指定步骤）

> 必须用上面这个 Python（3.11 venv）。WorkBuddy 自带的 3.13 装不上 faster-whisper / edge-tts。
> 若提示端口占用：`netstat -ano | findstr :8765` 找到 PID 后 `taskkill /PID <pid> /F`。

## 目录结构

```
AIAgent-clone/
├─ app.py              # FastAPI 后端（单文件，含任务队列/字幕排版/合成）
├─ config.json         # 模型、ffmpeg、抖音解析脚本路径、口型同步环境
├─ lipsync/            # 口型同步引擎（MuseTalk 1.5 本地推理）
│  ├─ run.py           # 命令行入口：底片+音频 → 唇形对齐视频
│  ├─ yunet.onnx       # 人脸检测模型（230KB，离线）
│  └─ vendor/musetalk/ # MuseTalk 代码（已去 ComfyUI/mmpose 依赖）
├─ static/index.html   # 前端单页（无框架，原生 JS）
├─ assets/             # ← 素材库（界面里可增删，删除进 _trash 可恢复）
│  ├─ fonts/           # 字体库：ttf/otf/ttc，自动读内部字体名
│  ├─ avatars/         # 形象库：数字人底片视频，也可放静态图（选用时自动转 6s 静帧底片）
│  ├─ bgm/             # 背景音乐库
│  ├─ voices/          # 参考音（供音色复刻，当前不参与合成）
│  ├─ voices.json      # 音色库：id/名称/基础音色/语速/音调
│  ├─ _cache/          # 静态图形象转出的静帧底片（自动生成）
│  └─ _trash/          # 素材删除回收站
└─ user_data/
   ├─ .current         # 当前项目指针
   ├─ <project_id>/    # 每个项目独立目录
   │  ├─ project.json  # 状态（文案/标题/参数/日志/发布记录）
   │  ├─ source_video.mp4 / audio.mp3 / words.json / subtitles.srt
   │  ├─ burn.ass      # 合成用字幕（每次按参数重新生成）
   │  ├─ final_video.mp4 / cover.png
   ├─ _dev/            # 调试产物归档，可直接删除
   └─ _trash/          # 删除的项目（可恢复）
```

## 五步链路与产出

| 步骤 | 能力 | 产出 |
|---|---|---|
| 01 文案仿写 | 抖音链接解析（失败自动重试）/ 上传本地视频、faster-whisper 转写、LLM 整理与改写 | `source_video.mp4`、文案（自动保存） |
| 02 标题话题 | 生成标题 / 短标题 / 话题，右侧实时预览 + 平台规则校验 | 标题、话题（自动保存） |
| 03 音频视频 | 音色/形象均读素材库；edge-tts 配音 + 逐词时间轴 → 自动断句字幕；**MuseTalk 口型同步** | `audio.mp3`、`words.json`、`subtitles.srt`、`lipsync.mp4` |
| 04 视频剪辑 | 画面上拖动字幕/封面标题 + 滚轮改字号，6 个参数真实驱动 ASS 烧录；封面即改即预览 | `final_video.mp4`、`cover.png` |
| 05 发布上传 | 汇总发布单、多平台选择、发布记录、打开产物目录 | 发布单 + 记录 |

## 剪辑参数（全部真实生效）

同一套换算同时用于前端预览和 ffmpeg 烧录，做到所见即所得：

| 参数 | 范围 | 作用 |
|---|---|---|
| 字号 | 70–140 | 字幕字号（100 ≈ 40px @720 宽） |
| 字幕宽度 | 40–100 | 字幕区宽度占比，直接决定每行字数与折行 |
| 行距 | 100–200 | 行间距（相对字号百分比） |
| 位置 X / Y | 10–90 / 20–95 | Y 为字幕底边高度，建议 80–90 落在安全区 |
| 顶部标题字号 | 0–20 | 0 关闭标题条 |
| 预置样式 | 黄字黑边/白字黑边/白字红边/黄底黑字 | 字色、描边、底框 |
| 字体 | 读字体库（数黑体/普惠体/自上传） | 同一字体文件同时用于浏览器预览与 ffmpeg 烧录 |

折行做了「按行数均分 + 孤字回补 + 标点不落行首」，避免最后一行只剩一个字。

**口型同步（MuseTalk 1.5）**

第三步「口型同步」卡片，选好形象后一键生成，剪辑页自动优先用它当底片。

- 模型：`MuseTalk 1.5`（unet 3.2G fp16）+ dwpose/face-parse/sd-vae/whisper-tiny，权重在
  `D:/Comfy-Desktop/ComfyUI-Installs/ChengGe-ComfyUI/models/diffusers/TMElyralab/MuseTalk`
- 环境：复用 ChengGe-ComfyUI 的 venv（torch 2.10+cu130 / diffusers / librosa 已装），路径写在
  `config.json → lipsync.python`；代码里已去掉 ComfyUI 的 `folder_paths`、mmpose 依赖
- 人脸定位：OpenCV `FaceDetectorYN`(YuNet, 230KB 离线模型)，按「鼻尖上方一个鼻尖-下巴距离」换算 bbox，
  与原版 landmark 公式一致；漏检帧沿用上一帧，避免跳帧
- 长音频：底片帧序列按音频总帧数循环取用，逐帧推理贴回，内存只驻留一轮底片；
  遮罩（face parsing）按底片帧缓存，长视频不再逐帧重算
- 显存：约 4GB。开始前会检查空闲显存，不足 3.2GB 直接提示先关掉占显存的程序（如本地大模型）
- 耗时参考（RTX 5070 Laptop 8G）：175s 音频 @25fps（4372 帧）约 9-10 分钟，含模型加载

**交互式定位（所见即所得）**
- 剪辑页右侧「底片」模式：直接拖动画面里的字幕改位置 X/Y，鼠标滚轮改字号，滑杆同步反显
- 封面：拖动预览里的金色标题改横向/纵向位置，越界会自动收在 3% 安全区内并把实际值写回滑杆
- 素材库：字体、BGM、形象、音色四类统一增删；上传字体时自动读 family 名并做一次渲染探针，
  确认 libass 真能加载（否则退到下一个候选名），避免选了字体却被静默回退
- 静态图形象：形象库直接放 jpg/png，选用时后端用 ffmpeg 裁成 720×1280、6s 静帧底片（缓存在
  `assets/_cache/`），下游合成链路完全不变

## 接口（供二次开发）

- 状态：`GET /api/state`、`POST /api/save`（字段级自动保存）
- 项目：`GET /api/projects`、`POST /api/project/new|open|delete`
- 任务：`POST /api/extract|rewrite|tts|digital_human|edit`（默认返回 `{job}`），`GET /api/job?id=`
- 字幕：`GET /api/srt`、`POST /api/srt_save`、`POST /api/srt_rebuild`
- 封面：`GET /api/frame`（原分辨率抽帧预览）、`POST /api/cover`（精修出图）
- 素材库：`GET /api/library`、`POST /api/lib/upload`（kind=font|bgm|avatar|voice）、`POST /api/lib/delete`
- 音色：`GET /api/voices`（含 catalog / refs）、`POST /api/voice_add|voice_delete|voice_reset|voice_preview`
- 其它：`GET /api/avatars`、`GET /api/bgm_library`

## 性能（本机实测：Ultra 9 275HX / 64G）

- 3 分钟 720×1280 成片合成：**8–10 秒**（libx264 veryfast + CRF21）
- 全自动出片（改写→标题→配音→成片→封面，900 字）：**约 25 秒**
- 配音 900 字：约 10 秒（edge-tts 流式，边合成边出字幕轴）
- 状态接口：ffprobe 结果按「路径+mtime+size」缓存，重复请求不再起子进程

## 已知限制

- **口型同步的边界**：只驱动唇形，不改表情/头部姿态；底片分辨率低于 720p 时人脸区会偏软（界面会提示）
- **底片重复感**：素材库形象多为 9 秒，长文案会循环多次；建议录一段 3 分钟竖拍出镜视频替换。
- **抖音解析依赖第三方页面结构**，偶发限流（已自动重试一次），失败时可直接上传本地视频。
- **平台自动上传未接入**：需各平台创作者授权，当前为「成片导出 + 文案复制」闭环。
- **音色复刻未接入**：音色库里的可合成音色基于 edge-tts（含语速/音调参数）；`assets/voices/`
  下的参考音只作素材留存，克隆引擎接入后才可用于复刻本人音色。
