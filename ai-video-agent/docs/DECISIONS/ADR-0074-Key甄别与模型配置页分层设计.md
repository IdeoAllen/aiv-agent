# ADR-0074 · Key 甄别与模型配置页分层设计

- 日期：2026-12-01
- 触发：成哥给出 `sk-2315…4e20` 问「这个可以不？」，并要求「把模型配置页面也按本地和云端大方向严谨的设计下，一定要有层次要清晰简洁」
- 性质：**只读取证 + 纯前端只读展示改造**；不启动 4.0、不改后端/契约/DB/调度器、不新增可交互控件、不改动 4.0 六张卡与任何字段

---

## 一、Key 甄别结论（5/5 实测 PASS，非推断）

成哥给的 `sk-2315…4e20`（完整值不落文档，报告只存 `key_mask=sk-2***4e20` 与 sha256 前 16 位）。

| 判据 | 方法 | 结果 |
|---|---|---|
| 形态 | 生产 `engines.classify_llm_key()` | `sk-` + 32 位 hex = **阿里百炼 / DashScope 标准形态**；`kind=openai-compatible`、`usable=true` |
| 归属 | sha256 与加密 keystore 各槽位逐一比对 | 与 `dashscope` 槽位**完全相同**（`8cfb77def8d72154`），其余 4 槽位均空；即**当前 8765 / ADR-0073 已在生效的那把** |
| 可用性 | 用该 Key 真发 `qwen-plus` 请求 | **1.13s 返回「连通正常」**（16+3 tokens），Key 有效 |
| 火山排除 | 同 Key 试探 `ark.cn-beijing.volces.com/api/v3` | **401 AuthenticationError** —— 证实不是火山方舟 Key（火山为 UUID 形态、不同鉴权体系） |

**结论：可以用，而且已经在用，无需重新填写。** 它正是 ADR-0072 拍板「云端版收敛阿里百炼一家」、ADR-0073 实测跑通的那把凭证，`/api/models/llm-status` 显示 `active=dashscope / qwen-plus / usable=true`。

严谨提醒（承接 ADR-0063 豆包账号甄别）：
- 若成哥本意是「这是火山方舟的 Key、想接火山」，则**判断不成立**：火山方舟 Key 是 UUID 形态（`xxxxxxxx-xxxx-…`），4.0 文案主云商本就是阿里云百炼（`/chat/aliyun/` + `/text/bailian_app/` + `model||"qwen-plus"`），本项目云端版一家收敛的也是百炼。
- 该 Key 是 `sk-` OpenAI 兼容形态，与飞书 `cli_`、豆包网页版（无公开 API）互不相通。
- 密钥全程不落明文：验证脚本 `_adr0074_key_verify.py` 通过环境变量接收，报告仅存掩码与哈希；页面不展示 Key。

---

## 二、4.0 只读取证（模型配置页原文）

取证源：`ai-video-agent/_reference/asar_extracted/dist/assets/`（**未启动 4.0**）。

- 页面组件 `index-CeKYUKZs.js`：页头 `o("h1",null,"服务与模型配置")` + `"配置会自动保存"`；`config-page-head` / `config-main-scroll main-box` / `config-form`。
- **六张 `<section class="config-card">`**，标题与顺序（国内版）：
  `文案生成与改写` → `标题话题生成` → `音频服务配置` → `视频服务配置` → `数字人视频服务` → `视频剪辑配置`。
- **三段网格容器（布局分组，无可见分组标题文字）**：`config-grid--top`（前 2 卡）/ `config-grid--services`（中 2 卡）/ `config-grid--bottom`（后 2 卡）。
- **无「本地 / 云端」一级语义分组、无 tab、无折叠、无 h3**：`云端` x0、`分组` x0、`tabs` x0、`fieldset` x0、`h3` x0。
- 本地/云端区分**下沉到卡内 `radio-group`**：`系统自带 / 阿里云`（文案、标题）、`本地声音算法 V1 / V2 / MiniMax`（音频）、`免训练 / 训练数字人视频服务`（视频）、`CPU 普通剪辑 / GPU 快速剪辑`（剪辑）。
- 默认 `wordService:0 / titleService:0 / voiceModelType:1 / videoServiceType:"video_sync" / batchSize:8 / videoClipEncoder:"libx264"`（`index-BXoHkM23.js::normalizeUserApiData`）——**默认即本地优先**。
- 阿里云硬编码：`index-D6FiXhm3.js` → `/chat/aliyun/` + `model||"qwen-plus"` + `/text/bailian_app/`。

**关键判断**：4.0 每张卡内部本来就同时含「本地 / 云」二选一，因此把整张卡硬判给「纯云」或「纯本地」都**不严谨**。层次应体现在「版本方向（发行态）」这一层，而不是拆卡。

---

## 三、设计：四级层次，卡片零改动

| 层级 | 内容 | 数据来源 | 是否新增控件 |
|---|---|---|---|
| 一级 · 版本方向 | 顶部两列只读对照：云端版 / 本地版，各 4 行（算力来源、改写模型、支持终端、单条成本）+ 底部一行发行态/链路/恒本地边界说明 | `/api/models/capability` 的 `editions` 真值 + `/api/models/llm-status` 的 `edition/active` | **否**（只读展示） |
| 二级 · 服务分组 | 三个分组小标题「文案与标题服务 / 音视频服务 / 本地渲染与剪辑」，对应 4.0 三段网格显式化 | 4.0 `config-grid--top/--services/--bottom` | 否（纯标题） |
| 三级 · 六张卡 | 4.0 原文、控件、文案、**逐字不动** | 原 ModelsPage.vue | 否 |
| 四级 · 卡内选择 | 4.0 原生「系统自带（本地） / 云 API」语义 | 4.0 radio 原文 | 否 |

### 落点
- 唯一改动文件：`webapp/src/pages/ModelsPage.vue`（前端）。
- 新增只读拉取：`onMounted` 两次 GET（`/api/models/capability`、`/api/models/llm-status`），**无写请求**、失败时留空不渲染方向层（不造假）。
- 方向层所有字段均为 `editions` 真值的直接映射；`edition` 为空时如实回落 `profile.default=local` 显示「当前发行态：默认（本地优先）· 版本由发行包注入」，**不冒充云端版**。
- 底部如实标注 `剪辑 / 封面 / 发布恒本地（editor / cover / publisher）`，取自 `editions.cloud.local_only`。
- 样式全部使用主题变量（`--tx/--tx2/--line/--sheet/--panel`），6 主题自适应；≤720px 方向卡堆叠为单列。

### 为何不算「自创界面」
- 4.0 本就有三段网格容器，本轮只是把**已有的隐含分组**显式化并补一层**版本方向只读对照**（数据取自 ADR-0072 已落地的 `editions`），属「后台落库 + 静默回填已有字段」的展示层延伸。
- 未新增任何下拉 / 输入框 / 按钮 / 结果面板 / 建议值 / 自定义表，未改任何 store、契约、后端接口。

---

## 四、验证（有图有数据）

- `_adr0074_key_verify.py`：**5/5 PASS**，报告 `工程底座/验证证据_ADR0074/key_verify_report.json`。
- `_adr0074_models_probe.py`：桌面 **6 主题 + 375 移动端 = 7 视口，13/13 PASS**：
  - 6 主题 + 移动端全部渲染；4.0 页头原文保留；三段分组标题齐全；六张卡逐字未动。
  - 方向层渲染云端版/本地版、含阿里百炼 + qwen-plus + ¥0.11~0.24 + ¥0 真值；底部如实标注发行态与恒本地边界。
  - **源码级零删改**：6/6 卡去缩进后逐字一致（仅缩进层级变化）、`save()`/`toggleVideo()` 完全一致、控件标签数 16=16。
  - 全视口 `overflowX=0 / badCount=0 / overlap=0 / pageerror=0`；桌面双列、移动端单列。
- 对比度实测（WCAG）：6 主题方向层 label 最低 **6.07**、数值最低 **13.47**（AA 门槛 4.5）。首版用 `--ink3` 在深空蓝主题偏暗（#6E86AA），已改 `--tx2/--tx` 收紧。
- 同视口同主题前后对比图：`工程底座/验证证据_ADR0074/对比_模型配置页分层设计.png`（改前取 ADR-0070 基线 `tablet768_05_models.png`，改后 `修后/tablet768.png`，均 1536×2048）。
- 三门禁 PASS（brand_guard / contract_audit / release_check HARD 0 / WARN 4 既有项）；全站 **83 项 PASS 75 / FAIL 0 / 100%**；health 200、classic 200（51 路由）。
- `npm run build`（含 `vue-tsc --noEmit`）通过；新入口 `index-BBysQcMq.js`，已同步 `server/app/web_dist/`。

---

## 五、边界与交付

- **前端 chunk 已同步、首页 FileResponse 每次读磁盘**：窗口按 **Ctrl+R** 即可看到；后端未改、无需重启。
- 方向层是**只读展示**，不提供运行时切换版本：`AIV_MODEL_EDITION` 由发行包注入，切换属打包期行为，不做成 tab（4.0 无 tab）。
- `current edition` 在 `llm-status` 需重双击 `启动系统.bat` 才带出（ADR-0072 遗留）；页面对此如实回落「默认（本地优先）」，不造假。
- 4.0 卡内控件本轮保持 `select`（4.0 原为 radio），属 ADR-0045/0056 既有偏差，**本轮不擅自回退**。
- 未改 `capability.json`、`capabilities.json`、任何后端文件、DB、调度器；火山不删仅兜底。

备份：`工程底座/模型配置页分层设计备份_20261201_094345/`（3 文件）。
证据：`工程底座/验证证据_ADR0074/`（key_verify_report.json / 修后 6 主题+移动端+768 截图 / models_probe_report.json / 对比图）。
脚本：`_adr0074_{key_verify,models_probe,shot768,compare}.py`。
