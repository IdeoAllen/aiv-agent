# ADR-0031 · Step1 界面收敛：严格对标 4.0 的「提取文案」形态

- 日期：2026-11-28
- 状态：生效（**修正 ADR-0030 的前端呈现，不推翻其后端实现**）
- 触发：成哥看过 P1 落地界面后明确「**界面不要复杂化，严格对标 4.0 实现方式**」
- 依据：`ADR-0030`（P1 输入端拆解）、`ADR-0019`（内容优先 / 关键动作直给）、4.0 `app.asar` 只读取证

## 背景 / 触发

ADR-0030 落地 P1 时，我在 `Step1Copy.vue` 新增了一整张「爆款拆解」卡片：
输入类型下拉、来源链接第二个输入框、「开始拆解 / 应用建议值」两个按钮、
3 列结果网格（钩子 / 情绪 / 估算时长 / 配音建议 / 视频类型 / 人设 / 结构 / 关键词 / 模板）、
以及合规说明行。同时原有的「提取文案」卡里也有一份抖音链接输入框——**同一字段重复出现**。

成哥的纠偏指向的是一个产品原则：**对标 4.0 是按它「怎么实现」来，不是把我方的结构化结果摊到界面上**。
P1 的能力应该在后台完成，界面只留一个入口、一个动作、一个结果编辑区。

## 取证（4.0 真实形态，只读取证，未启动复刻对象）

从 `C:\qiboshi\4.0\MetaHuman-V2\resources\app.asar` 按 UTF-8 字节提取 Step1
（`copywriting-container` / `writing-panel`）的编译模板，还原出的真实结构是：

```
section.writing-panel
  div.source-row
    label "抖音视频链接"
    input  placeholder "粘贴抖音视频链接"  v-model linkInput
    button.action-button--extract "提取文案"  onClick extractTheVideo
  div.editor-card
    div.editor-toolbar
      div.editor-title  h3 "文案内容"
                        p  "提取后可直接编辑，改写结果会覆盖当前内容"
      div.rewrite-controls  （对比 / 智能改写 / 自定义改写 …）
```

**4.0 没有**：拆解结果面板、钩子/情绪/关键词展示、输入类型下拉、第二个链接框、
第二个动作按钮、进度百分比。「提取文案」是唯一主动作，结果**直接落进「文案内容」编辑器**。
（4.0 后端确有 `parseDouyinLink` 本地解析 + 云端兜底，但那是数据侧，不是界面元素。）

## 决策

1. **界面 1:1 收敛为 4.0 source-row 形态**：
   - 删除整张「爆款拆解」卡（含结果网格、输入类型下拉、来源链接第二框、双按钮、合规说明行）；
   - 「提取文案」卡只保留 **1 个 label「抖音视频链接」+ 1 个输入框 + 1 个「提取文案」按钮**；
   - 删除重复的第二处链接输入、本地音频选择、「粘贴 / 配置」按钮、进度条与百分比；
   - 左列第二张卡标题由「原始口播文案」改为 4.0 的 **「文案内容」**，
     并补上 4.0 的说明「提取后可直接编辑，改写结果会覆盖当前内容」；
   - 右列「改写文案」保持不动（对应 4.0 `rewrite-controls`）。
2. **P1 后端能力全部保留，只收敛呈现**：
   - `inspiration_engine.py` / `inspiration_store.py` / `routers/inspirations.py` /
     `0006_closed_loop.sql` 的 `inspirations` 表 / `projects.inspiration_id` 回连 /
     `capabilities.json`（`douyinUrl` = wired、`phase=P1`）——**一行不改**；
   - `flow.ts::extractText()` 改为唯一动作：把输入框内容送 `/api/inspirations`（本地零网络拆解）
     → 清洗分享口令噪声 → `suggestions.source_text` **直接覆盖「文案内容」编辑区**
     → `video_type / persona / tts_emotion` **静默回填**已有下拉 → 保存；
   - **界面不展示任何结构化结果**，拆解结果只落库、只回填，不渲染。
3. **删除 P1 遗留死代码**：`analyzeInspiration()` / `applyInspiration()` / `pasteLink()`
   与 `inspirationRaw / inspirationKind / inspirationBusy` 三个状态（已无界面调用）；
   保留 `uploadSourceAudio()` 与 ASR 兜底分支作为无粘贴文本时的能力保底。
4. **流程语义对齐 4.0**：一个输入、一个按钮、结果直接可编辑。
   `douyinUrl` 输入框接受「链接或分享文本」，链接只提取其中的 URL 登记 `source_url`，
   长文本仅送本地引擎，不塞进链接字段、不发起对外请求。

## 不变项（回归护栏）

- **合规红线不变**：不抓平台、不绕过反爬、不存第三方全文、零网络；
  对标产品「链接 → 平台取原文」仍**不 1:1 复刻**（与零配置 / 零网络红线冲突）。
- `capabilities.json` 的 `controls` 数组与 `version 1.2` **不动**，`douyinUrl` 仍 wired；
  P0 `stage_metrics`、8-stage 契约、调度缓存哈希 **不动**。
- 壳层底栏（ADR-0023 `StepStatusBar` 物理隔离）、6 主题、经典皮肤挂载顺序 **不动**；
  本轮只改 Step1 画布内两张卡，**未触碰底栏，也未使用 sticky/浮层**。
- 发行包零配置结构、首次播种账号与离线授权、启动项唯一性（ADR-0028）**不动**。
- **不对任何写路由发空 body 探测**、删除/移动用户数据先列清单等确认 —— 历史红线不变。
- 交付包同步继续 **零删除**，历史 hash assets 不清理（发客户前 `--clean` 须另行确认）。

## 证据（真实跑过，非声明）

- `npm run build` **两次均 PASS**（含 `vue-tsc` 类型检查）；最终 live index =
  `assets/index-BMpDZpj0.js`，与交付包 `index.html` 逐字节一致。
- `contract_audit.py --strict` **PASS**（66 控件 / wired 37 / ui_only 25 / UI 标注 True）；
  `brand_guard.py --strict` **PASS**（Tier1=0）；`release_check.py` **PASS**（HARD 0，
  WARN 4 为可选 provider 常量）。
- **当前构建产物文案核验**（`ai-video-agent/app/web_dist/assets/*.js`，每次构建清空重建）：
  旧文案「爆款拆解 / 应用建议值 / 对标内容要点 / 本地规则引擎 / 开始拆解」**全部 ABSENT**；
  新文案「文案内容 / 提取文案 / 粘贴抖音视频链接或分享文本 / 提取后可直接编辑」**全部 HIT**。
- 交付包 `web_dist` 增量同步两轮（16~17 新增 / 1 覆盖 / 零 mismatch、零删除），
  `ALL_DEV_FILES_SYNCED=True`。
- 精确停 5.8 路径下 `叙影.exe` 后重启（清 `ELECTRON_RUN_AS_NODE`）：
  `ROOT=200`、`CLASSIC=200`、`/api/inspirations/health` → `ok:true, network:"none", phase:"P1"`、
  `/api/metrics/health` 仍如实 `phase:"P0"`；窗口 `叙影 · 视频工作台`，8765 由包内 python 监听。
- 改动前备份：`工程底座/Step1界面收敛备份_20261128_114058/`（开发态 2 文件 + 交付态 index.html）。
- `git diff --numstat`：Step1Copy.vue 14+/81-、flow.ts 净收敛，纯 LF、无 U+FFFD、无 CRLF 全量重写。

## 遗留与取舍

- **本地音频上传入口从 Step1 收起**：4.0 无此元素。能力未删（`uploadSourceAudio()` +
  ASR 兜底分支仍在），若后续要恢复，加一个次要按钮即可，不影响本决策。
- **拆解结果不再可视化**：这是刻意取舍。结构化结果仍在 `inspirations` 表可查
  （`GET /api/inspirations`），只是不进 Step1 界面；如需复盘视图，应放在数据侧而非生产画布。
- **双闭环仍未全闭合**：P0 数据闭环 + P1 首端拆解已补，**P2 末端发布 / 效果回流 /
  对标再拆解仍缺**（`publish_metrics` / `v_benchmark` / `publishes` 扩展列已建未写入）。
- **83 项全站验收未重跑**：本轮仅前端 Step1 收敛，无既有功能回归面；
  基线仍 83 项 / PASS 77 / FAIL 0 / SKIP 5。
