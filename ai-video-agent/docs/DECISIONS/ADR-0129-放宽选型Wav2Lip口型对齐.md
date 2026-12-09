# ADR-0129 · 放宽选型到 Wav2Lip，口型与声音同时动态兑现

- **状态**：已实现、判据先行、真跑通过、零回归通过（2026-12-08）
- **授权**：owner 对「口型还没有对」的 4 选项回「**干**」（2026-12-07），授权上一轮计划一次做完、中途不请示
- **判据**：`.workbuddy/ADR0129_口型对齐_20261207/01_判据_V1.0.md`（J-W0~J-W4，**原文冻结未改**）
- **证据**：`facts_ADR0129_口型对齐三条_20261208_085433.json`、`facts_ADR0129_零回归复核.json`、`facts_ADR0129_产品代码改动补记.json`
- **关联**：ADR-0124 七条契约 / ADR-0125 方向纠偏 / ADR-0126 B 方案进包 / ADR-0126 补记四（声音动态）/ ADR-0127 硬边界 / ADR-0128 参数契约

---

## 一、背景

owner 看 ADR-0128 三段成片后两次反馈「还是没有对口型啊，形象和声音都要是动态的」「口型还没有对」。

历史真值（只读复核，不重跑）：
- 声音动态：ADR-0126 补记四已兑现，`50_声音动态_三条真跑.py` 41/41，`tts` 3/3 `degraded=false` 真克隆。
- 形象动态：累计 5 轮未成。ADR-0126 包内 MuseTalk 在 8GB GPU 单条约 54min > 2700s 超时（链路全通、算力不足）；ADR-0127 坐实 4.0 用 LipSyncPro 私有 checkpoint + 闭源 PYZ，「不连 4.0 / 不搬闭源引擎 / 自己实现」下物理上无法 1:1 复现。

结论：在全部红线保留前提下真口型做不到；要打破必须改一条。owner 选择**放宽选型到 Wav2Lip**（本机 7 月跑通过、8GB 显存可跑、真对口型）。

## 二、红线变更（唯一放宽项）

| 项 | 状态 |
|---|---|
| 严格按 4.0 选型（LipSyncPro / IndexTTS2） | **放宽**：数字人唇形改用 Wav2Lip 开源权重；音色仍用包内 Qwen3-TTS（未动） |
| 不连 4.0 / 不启 35005 / 不 import 闭源 `.pyd` / `.pyz` | 保留（env_audit `m40_disabled=true`、零 4.0 路径） |
| 整包自足、不依赖柏昂本机能力 | 保留（权重 + 运行时进包，动态端口只听 127.0.0.1） |
| 界面不改 / 不新增表 / 不新增引擎字段 | 保留 |
| 零配置任何机器可用 | 保留（无 GPU 或权重缺失仍回落 `photo+ffmpeg`） |
| 免费引流 / 本地版免激活 | 保留 |

明确代价（授权时已讲清）：Wav2Lip ≠ LipSyncPro；**只改嘴部，不驱动身体 / 手势 / 姿态**；「形象动作动态」不在本 ADR 范围。

## 三、冻结判据（判据先行，失败改实现不改判据）

| 编号 | 内容 |
|---|---|
| J-W0 | 前置坐实：Wav2Lip 权重 / 人脸检测权重 / 包内 py313+torch CUDA / 3 形象视频 / 3 参考音频全在位 |
| J-W1 | 包内服务：Wav2Lip 权重与运行时进两包、云包不带；动态端口，不写死 8193/8197/D 盘路径 |
| J-W2 | 零本机标记：env 只含包内动态端口 URL，`AIV_M40_DISABLE=1`，4.0 已禁用 |
| J-W3 | 三条：`avatar.degraded=false`、`real=true`、`frames>0`；`tts.degraded=false` 真克隆；`publisher.dry_run=true` |
| J-W4 | 口型真动硬证：三条成片各抽帧 md5 互异数 > 1（防静态底片冒充） |

## 四、实现

1. **前置坐实后再动手**（吸取 ADR-0127「先删后坐实」教训）：本机定点取证 `ComfyUI_wav2lip` 节点 → `Wav2Lip/wav2lip_node.py` 核心推理 `wav2lip_()` 是纯 PyTorch、**不依赖 ComfyUI**；`wav2lip_gan.pth` 139MB 为 TorchScript 完整模型（非 state_dict），forward 契约 `(B,1,80,16)+(B,6,96,96)→(B,3,96,96)`；`s3fd` 人脸检测权重在位；包内 `py313 + site313` 有 torch 2.10+cu130 / CUDA True / cv2 / librosa；3 个形象视频在位。
2. **包内能力层**（`60_构建Wav2Lip能力层.py`）：Wav2Lip 源码 + 2 份权重复制进两包 `capabilities/wav2lip/`（各 235.8MB），云包不带；只新增、不删现有 18.4GB MuseTalk 能力层。
3. **包内服务**（`wav2lip_server.py`）：复用产品既有 `self_lipsync.py` 的 `comfy` 协议（`/system_stats` + `/prompt` + `/history` + `/view` + `/stats`），纯标准库 HTTP、只听 127.0.0.1、动态端口。**产品前端 / 界面 / 表零改**。
4. **2 个实现层差异，按「改实现不改判据」修包内服务**：torch 2.10 默认 `weights_only=True` 加载不了 TorchScript zip → 改 `torch.jit.load`；`sfd_detector` 权重加载路径对齐包内布局。冒烟 **198 输入帧 → 253 输出帧 / 20.9s / 252 帧 md5 互异**，比 MuseTalk 快两个数量级，算力死结破除。
5. **产品后端 1 处最小回显修复**（如实登记，见 `facts_ADR0129_产品代码改动补记.json`）：`avatar.py` 真唇形成功分支 payload 漏透传 `frames`（`self_lipsync.run()` 本就返回真帧数），导致冻结判据 J-W3 `frames>0` 落空。改实现补透传既有字段，判据原文未改；四处同步 md5 `52a313ab8c1f…` → `7e0c9e7b97ca…` 全等；改前备份 `工程底座/ADR0129_avatar_frames透传改前备份_20261207_173432/`。
6. **验证实现 3 处修复**（判据 / 产品代码未动）：`http()` 返回 `(status, data)` 契约；交付目录改时间戳独立目录（避开被系统锁住的旧文件，不删不覆盖用户数据）；`probe_frames()` 改用唯一时间戳目录、不再 `shutil.rmtree` 旧目录（避免 safe-delete 红线拦截导致记录丢失）。首跑 / 复跑 / 三跑 / 后台跑的 facts 与日志一律存档不抹改。

## 五、真跑结果（数值读 `facts_ADR0129_口型对齐三条_20261208_085433.json`）

**45/45 · FAILED=0 · 488.0s**。三条真实抖音文案，产品原生 `/text/douyin/` → `/api/projects` → `/api/jobs` 8 stage 全自动，声音克隆与包内 Wav2Lip 唇形同时启用。

| 组 | 音色（voice_applied） | avatar frames | 成片 md5 前 12 | 规格 |
|---|---|---|---|---|
| A 萌娃太极拳 | 中年3.wav | 274 | `e17a6a32546d` | 1080×1920 / 30fps / H.264+AAC |
| B 歪马鲜酒铺 | 深夜电台女1.WAV | 1083 | `36142f199a61` | 同上 |
| C 金毛团子 | 成哥音频.m4a | 2149 | `9fa35f11dfc0` | 同上 |

- 三条 8 stage 全 succeeded；`tts` 3/3 `degraded=false` / `voice_clone_supported=true` / `real=true`；`avatar` 3/3 `degraded=false` / `real=true` / `network=false` / `frames>0`。
- 三条成片各自抽 4 帧 **md5 4/4 互异**（J-W4 硬证）；三份成片 md5 两两互异；三条 `tts.wav` md5 互异。
- `publisher` 恒 `dry_run`（未真发）；`env_audit.clean=true`，两 URL 均为包内动态端口（64841 / 64850），`m40_disabled=true`。
- 收尾 `port_closed=true`，8765 + 两包内服务全关。

## 六、零回归（数值读 `facts_ADR0129_零回归复核.json`）

**13/13 · FAILED=0 · 54.9s**：七门禁全 rc=0；三包 `server` 各 207 文件 0 差异；四处 `web_dist` 31 文件 0 差异；4 关键适配层四处 md5 全等（`avatar.py` 新 md5 四处一致）。

## 七、交付

`.workbuddy/ADR0129_口型对齐_20261207/交付口型对齐_20261208_085433/` 三份 MP4 + 三份配音 WAV，均为文件本体呈现，未发布、未上云。

## 八、边界与未决（如实）

- **Wav2Lip 只改嘴部**：不驱动身体 / 手势 / 姿态。「形象动作动态」仍未达成，需另立 ADR。
- **算力**：8GB GPU 单条唇形 18.8~32.0s 真推理 + 逐帧下载/重编码，三条总 488.0s；比 MuseTalk ~54min 已可用，但客户机无 NVIDIA GPU 仍回落 `photo+ffmpeg degraded=true`。
- **许可**：Wav2Lip / s3fd / SD 相关再分发许可待法务复核；未真发、未对外分发、未声称法务复核完成。
- **未做**：未重打包、未刷 exe 图标、未做两客户包六章 E2E、18 张 UI 截图；17GB×2 既有能力资产未删。
- **历史挂起**：ADR-0126 B3.1（MuseTalk 真唇形）仍 `degraded=true` 口径不改；ADR-0127「按 4.0 自研」实施暂停待 owner 3 选 1（停 / 只做音色侧 / 放宽红线）。

## 九、历史不抹改

ADR-0124~0128 原文、各轮 facts（首跑 6/15、二跑中断、三跑超时、后台跑 38/45）、日志、MEMORY 全部保留；本 ADR 只追加，不用新结论覆盖旧结论。最终 facts 中 `zero_code_change=True` 为验证脚本模板字段，以 `facts_ADR0129_产品代码改动补记.json` 为准。
