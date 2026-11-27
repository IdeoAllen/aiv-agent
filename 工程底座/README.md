# 爆款口播智能体 · 工程底座

> 建立时间：2026-11-26 18:10
> 作用：把「系统在哪、数据在哪、之前产物在哪、怎么调度」一次性说清，避免东西散落找不到。
> 本目录全部为**新增文件**，未移动/改名/删除任何原有文件。

## 一、之前的产物都放在哪里（回答「之前没建工作目录」）

我此前确实**没有在 5.8 里建过工作目录**，只在 5.8 根下放过 2 个 mp4。所有中间产物都在 WorkBuddy 平台自动分配的**会话工作区**（不是我手动建的，也不在 5.8）：

| 内容 | 实际路径 |
|---|---|
| 会话工作区（所有临时脚本/解析结果） | `C:\Users\43594\WorkBuddy\spaces\2026_11_26_13-20-38\` |
| `app.asar` 解出的前端 js（377 个） | `…\spaces\2026_11_26_13-20-38\asar_dump\` |
| 前端 API 路由清单 / 文件清单 | `…\asar_routes.txt` / `asar_files.txt` |
| 渲染轮询脚本 / 抽帧 / 界面截图 | `…\watch_render.py` / `real_talk_frame.png` / `real_instance_shot.png` |
| 测试成片（源） | `C:\Users\43594\Desktop\爆款口播视频智能体数据\数字人视频\2026_11_26_17_47_15_651710.mp4` |
| 测试成片（已复制进 5.8） | `5.8爆款口播智能体\真实口播测试视频_20261126_1747.mp4` |
| 工作日志 | `5.8爆款口播智能体\.workbuddy\memory\2026-11-26.md` |

→ 已把上述**会话产物副本**收进 `工程底座\本次会话产物\`，原始 spaces 目录保持不动。

## 二、四块地盘，别混

| 地盘 | 路径 | 是什么 |
|---|---|---|
| 系统安装目录 | `C:\qiboshi\4.0\MetaHuman-V2\` | 商业软件发布包（**从未搬动**） |
| 用户数据目录 | `C:\Users\43594\Desktop\爆款口播视频智能体数据\` | 素材/音色/字幕/TTS音频/成片，软件运行时读写 |
| 5.8 项目目录 | `C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\` | 本工程：参考素材、测试成片、`craft-anything`、本底座 |
| 会话工作区 | `C:\Users\43594\WorkBuddy\spaces\<时间戳>\` | 平台临时区，换会话会变，**不要当资产库** |

## 三、本目录结构

```
工程底座/
├── README.md              ← 本文件（项目地图）
├── 本地API速查.md          ← 127.0.0.1:35005 接口与实测参数
├── 源目录资产清单.md       ← C:\qiboshi\4.0\MetaHuman-V2 盘点结果
├── run_talk.py            ← 可直接运行的调度脚本（wav → 数字人成片）
├── config-snapshot/       ← 更新配置/版本/后端日志快照（4 个小文件）
├── src-tts/               ← IndexTTS-1.5 完整源码（181 个 .py）+ 启动入口 + 文档
└── 本次会话产物/          ← 路由清单、抽帧、轮询脚本等副本
```

共 201 个文件 / 4.92 MB。**全部是文本、源码、小配置**，未复制任何模型权重、exe、dll、Python 环境、音频素材。

## 四、源码结论（重要修正）

之前说「本机全无源码」不准确，正确结论：

- ✅ **有完整源码**：TTS 子系统 `resources\backend\tts-2\indextts\` —— 开源 **IndexTTS-1.5**，181 个 `.py`，已收进 `src-tts\indextts\`。
- ⚠️ **半开源**：`kelong_tts2.cp310-win_amd64.pyd`、`infer_v2…pyd` 是厂商编译模块，无源码。
- ❌ **无源码**：主程序 `爆款口播视频智能体.exe`（Electron）、`resources\app.asar`（377 个构建后 js）、`backend\KrLongAI.exe`（PyInstaller，业务逻辑在内嵌 PYZ）、数字人渲染算法。需向供应商索取。
- ❌ `craft-anything\projects\` 仍为空，ArtCraft 复刻未产出。

## 五、怎么跑

前提：口播系统已在运行（主窗口 + `KrLongAI.exe` 监听 35005 + TTS 9880）。

```bash
# 用已有 wav 出片（本地路径会自动放进 tts音频 目录）
python 工程底座\run_talk.py --audio "C:\path\to\voice.wav"

# 指定数字人模型 + 另存成片
python 工程底座\run_talk.py --audio <wav或URL> --model "站立测试数字人.mp4" --out "D:\out\成片.mp4"
```

已实测：`2026_11_26_17_47_15_651710.mp4`，20.39s / 1080×1920 / H.264+AAC / 67.3MB，解码无错，画面为站立男数字人户外口播（带「仅供测试 不可商用」水印）。

## 六、还没做

- `/audio/generate/`（文案 → TTS）参数未确认：9880 只暴露 gradio 根路由、35005 未开放 openapi；空 body 报 `int(None)`。线索见 `src-tts\examples\cases.jsonl`（`prompt_audio` / `text` / `emo_mode`）与 `本地API速查.md`。
- 完整链路「文案 → TTS → 数字人」尚未跑通，当前脚本只覆盖「已有 wav → 数字人」。
- 大件资产（gpt.pth 3.48GB、s2mel.pth 1.2GB、w2v-bert 2.3GB×3、exe 204MB、py312 环境）**未复制**，需要时逐项确认后再搬。

## 七、统一归档（18:36–18:37，用户「都拿过来 / 有用都一并搬进工作目录」）

散落在 WorkBuddy 会话区与 D 盘的**项目本体 + 有用产物**已全部复制进 5.8 根目录统一管理，源目录一字未动。完整目录树与清单见：

- `5.8工作目录总览.md`（根目录，总索引）
- `项目文件复制清单_20261126.md`（批次 1：两个项目 + MD5 校验明细）

本底座新增：`asar_dump/`（381 个前端 js）、`会话素材/`（downloads/downloads2/skill_test）、`历史会话日志/`（3 个 md）、`本次会话产物/`（补齐 33 个散落脚本/清单/截图）。排除浏览器临时 profile `edge_yuanbao_profile/`。

## 八、底座收敛（19:45–19:55，用户「收底座」）

**目标**：2 套 UI / 6 个主题 / 1 个底座。原先 8765（clone 单文件）与 8766（工程版）两个后端并存；且工程版 `config.PORT=8765` 与实测 8766 不一致，导致 `/api/health/engines` 把回拉地址指向 8765、探测返回 404、m40 静默降级。

**做法**：找到 `hermes venv`（Python 3.11.15）同时具备两套依赖，用它跑**单一进程**，把经典皮肤作为子应用挂到 `/classic`。不装包、不反代、功能零损失。

| 项 | 收敛前 | 收敛后 |
|---|---|---|
| 进程 | 2 个（8765 clone / 8766 工程版） | **1 个**（8765 统一底座） |
| 端口 | 8765 + 8766 | **仅 8765**（8766 已释放） |
| 工程版 UI | `http://127.0.0.1:8766/` | `http://127.0.0.1:8765/` |
| 经典 4.0 UI | `http://127.0.0.1:8765/` | `http://127.0.0.1:8765/classic/` |
| 经典 API | `/api/*` | `/classic/api/*`（51 条路由，子应用） |
| 引擎自检 | `self_reachable=false` / HTTP 404 | **`self_reachable=true`** / `last_error={}` |

**改动文件**（原文件备份在 `工程底座\底座收敛备份_20261126_1950\`）：

- 新增 `ai-video-agent\app\legacy.py`：用 `spec_from_file_location` 把 `AIAgent-clone\app.py` 隔离加载成子应用挂到 `/classic`，两套项目都叫 `app` 也不会互相遮蔽；加载失败降级为诊断页，不拖垮主底座。
- `ai-video-agent\app\main.py`：在 SPA catch-all **之前**注册 `/classic`；`/api/health` 暴露 `ui` / `legacy_ui` 状态。
- `AIAgent-clone\static\index.html`：56 处绝对 URL 补 `/classic` 前缀，注入 fetch/XHR/img-src 运行时兜底，右下角加「⇄ 工程版」回跳入口。
- `webapp\src\pages\SettingsPage.vue`：外观卡片加「打开 4.0 经典界面」按钮；已 `npm run build`（`vue-tsc` 通过）。
- 新增 `工程底座\启动底座.bat`：一键启动。

**一键启动**：双击 `工程底座\启动底座.bat`，或命令行：

```bash
cd 5.8爆款口播智能体\ai-video-agent
AIV_PORT=8765 "C:\Users\43594\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

**登录**：工程版 `/` 需 `review_v9 / ReviewV9!2026`；经典皮肤 `/classic/` 免登录。
**未动**：35005 / 9880 商业引擎、`AIAgent-clone\user_data` 历史数据（其中 `project.json` 仍含旧 WorkBuddy 绝对路径，未擅自批量改）、61872 那个无监听端口的无关进程。
