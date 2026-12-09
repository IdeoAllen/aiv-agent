# ADR-0052 · 本地 ASR 转写能力落地（2026-11-29）

## 一、触发与授权
用户：「视频号要都加上转写能力」→ 上一轮给出 A 补本地 ASR / B 登录态播放 / C 上传素材
三方向待点头；用户回「干」。按 A 方向执行（B 与零配置冲突、C 改 UI 违反红线）。

## 二、只读取证（本轮新增，非复述 ADR-0051）
1. 视频号 `finder-preview/api/feed/get_feed_info` 全文 dump（1228 B）：
   `feedInfo` 仅 `description` / `coverUrl` / 计数 / `authorInfo` / `sceneInfo`，
   **无** `videoUrl` / `h264VideoInfo` / `mediaInfo` / `url_token` / `decode_key`。
   前端 `feed.4bbb0c43.js` 确有 `Video` 组件与 `h264VideoInfo.videoUrl` 判断，
   但那是数据结构定义，不是本次响应内容。
2. 唯一 `stodownload` 请求返回 `image/jpg`（封面）；`<video>`=0；
   点击播放类元素后仍无媒体请求；正文「可扫码前往微信观看此内容」。
3. 平台自己的网页版 feed 页
   `channels.weixin.qq.com/web/pages/feed?eid=<dynamicExportId>&context_id=...&entrance_id=1019`
   实测 302 → `support.weixin.qq.com/update/`，正文「当前微信版本较低，无法使用该功能」，
   即该入口只在微信客户端内可用。
4. **结论**：零登录态 / 不扫码 / 不绕过反爬条件下，视频号没有视频流，
   音轨 ASR 无米下锅。ADR-0051 的边界本轮再次坐实。

## 三、决策
补齐 **4.0 既有** `/text/douyin/transcribe/` 链路的本地 ASR，并让主路径回归
4.0「口播文案」语义：

- 4.0 `getDouyinText` 的云端返回物是口播文案；ADR-0050 因无云端服务降级为平台 `desc`。
  补上本地 ASR 后，`extract_copy` 改为 **ASR 优先 → 失败/无口播回落 `desc`**。
- 不新增 4.0 没有的引擎：ASR 是 4.0 既有路径的本地等效实现（与 ffmpeg/Pillow/SAPI
  自研等效栈同性质），**界面 / 4.0 路径 / 前端零改动**。
- 视频号链接无流 → 如实返回平台 `description`，**不冒充转写、不造假文案**。
- 无口播视频（如纯环境音）→ Whisper 返回空 → 如实回落 `desc`。

## 四、改动清单（3 个源码文件，前端 0）
| 文件 | 改动 |
|---|---|
| `adapters/local/engines.py` | 新增 `_bundled_asr_model()`：显式 `AIV_ASR_MODEL` 优先，否则自动定位 `<包根>/models/faster-whisper-base`，开发树回落历史 `"small"` |
| `app/services/douyin_extract.py` | ① `extract_copy` ASR 优先 / `desc` 兜底；② `_download` 对 `douyinvod.com` 补 `Referer: https://www.douyin.com/`（平台播放器自带请求头，非签名破解） |
| `工程底座/发行包/build_release.py` | 新增 `build_asr_assets()`：重建时从 `wheelhouse/*.whl` **只补不覆盖** 地恢复依赖、复制 `asr_assets/site_packages_extra`（playwright 三件套）与模型；`main()` 末尾调用 |

`Referer` 必要性实测：不带 → `HTTP 403 Forbidden`；带 → 200 / `video/mp4` / 9,545,581 B / `ftyp` 魔数。

## 五、随包资产（零配置、一键复现）
- `工程底座/发行包/wheelhouse/`：27 个 cp311 win_amd64 wheel
  （faster-whisper 1.1.1 / CTranslate2 4.9.1 / av 18.1.1 / tokenizers 0.23.3 /
  huggingface-hub 2.5.0 / onnxruntime 1.32.0 / numpy 2.4.6 / PyYAML / requests /
  urllib3 / charset_normalizer 3.4.1 及传递依赖；VAD 保持开启）。
- `工程底座/发行包/asr_assets/faster-whisper-base/`：
  `Systran/faster-whisper-base` int8，`model.bin` 145,217,532 B（≈138 MiB），
  `config.json` / `tokenizer.json` / `vocabulary.txt`（源 `hf-mirror.com`）。
- `工程底座/发行包/asr_assets/site_packages_extra/`：
  ADR-0050 已装的 playwright 1.65.2 / pyee 14.0.0 / cp311 greenlet，零下载复现。
- 当前发行包：`models/faster-whisper-base/` + `runtime/Lib/site-packages/` 已就位；
  修复脚本 `工程底座/_adr0052_install.py`（幂等，只补不覆盖）。

## 六、验证（全部真实执行）
| 项 | 结果 |
|---|---|
| 客户机等价（包内 3.11 / 零 env / 排除用户级 site-packages / 系统 Edge） | **17 PASS / 0 FAIL** |
| ├ `EYWde2KPleg`（有口播） | 返回 ASR 全文「给你500万，离开我儿子…」，非 `desc` |
| ├ `MjjJxnI-YgA`（纯乡音无口播） | ASR 空 → 如实回落平台 `desc` |
| ├ 视频号 `AN3oUfMFRO` | 真实 `description`，不冒充转写 |
| └ 包内模型自动定位 / import / 真 mp4 解析 | 全 PASS |
| 隔离实例 18776 真实 HTTP（`/text/douyin/`、`/parse/`、空输入） | **6 PASS / 0 FAIL** |
| 当前 8765 新代码实测 | 抖音口播全文 + 视频号 description，`code=0` |
| 三门禁 | brand Tier1=0 / contract 66-59 / 发行包 HARD 0 WARN 4（未增） |
| 全站验收 | **83 项 / FAIL 0 / 100%** |
| 编码 | dev CRLF / LF 各自基线，UTF-8 无乱码，dev/release byte_match |

**验收踩坑（记）**：全站验收需要完整底座。只起 `app.main:app` 而不带
`AIV_LEGACY_DIR` + `classic` 进 `PYTHONPATH` 时，`mount_legacy` 挂不上，
`/classic/` 与经典 `/api/*` 全 503 → 23 个 FAIL；按 `resources/app/main.cjs::startBackend()`
的真实 env 精确复现后回到 100%。`L2-13 /api/media/state` 曾报一次 `HTTP -1`（偶发连接异常，
手动探测 200），重跑即恢复，未改产品代码凑绿。

## 七、如实边界（勿误判为「全平台都能真转写」）
1. **视频号仍只能出平台描述文案**：平台零登录态不给流，本 ADR 没有也不可能绕过。
   要真转写需微信客户端登录态，与「零配置独立产品」冲突。
2. **无口播视频回落 `desc`**：不造假、不拼接。
3. `faster-whisper-base` CPU int8 属轻量自研等效层，识别质量不及云端大模型；
   错字/断句如实测样本所示，如实标注，不做静默润色。
4. 开发机 PATH 上有 WinGet ffmpeg（既有 `_ffmpeg()` 优先级 `AIV_FFMPEG → which → 包内 bin`）；
   客户机无本机安装时自动回落包内 `bin/ffmpeg.exe`，本轮已用 `AIV_FFMPEG` 显式验证包内链路。
5. 4.0 云端解析/云端 ASR 服务仍无凭据；本底座是本地等效，不是同一后端。

## 八、复现
- 重建发行包后，`build_release.py` 的 `build_asr_assets()` 自动补回依赖与模型，无需手工装。
- 单独修复当前包：`python 工程底座/_adr0052_install.py`。
- 模型重新下载源：`https://hf-mirror.com/Systran/faster-whisper-base/resolve/main/<file>`。

## 九、备份与产物
- 备份 `工程底座/本地ASR转写备份_20261129_215919/`（dev / release / build_release.py）。
- 报告 `工程底座/ADR0052_本地ASR转写_报告_20261129.md`。
- 探针/补丁/验证：`工程底座/_adr0052_probe_sph_stream.py`、`_adr0052_probe_webfeed.py`、
  `_adr0052_patch.py`、`_adr0052_patch_release.py`、`_adr0052_fetch_wheels.py`、
  `_adr0052_install.py`、`_adr0052_verify.py`、`_adr0052_http_verify.py`、
  dump `工程底座/_adr0052_sph_dump/`。
