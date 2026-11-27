# 品牌与 UI 复刻痕迹盘点（2026-11-26）

> 范围：`D:/AI/craft-anything/projects/ai-video-agent` 全库（含随包代码、静态资源、文档）。
> 目的：为「① 结合设计哲学重构 UI/UE，明显区别于复刻项目；② 全面剔除原品牌信息、杜绝版权问题」提供处置依据。
> 口径：**「原品牌」= 上游 4.0 参考软件及其厂商**（`KrLongAI` / `MetaHuman-V2` / `创舰` / `qiboshi` / `口播智能体 4.0` / `星际控制台` 等）。
> **「自有品牌」= 用户（成哥）及其资产**（`成哥坐姿*.mp4`、`成哥音频*.m4a` 等），一律保留。

---

## 一、UI/UE 复刻痕迹（任务 1）

当前前端代码里存在**自认的 1:1 复刻**表述，不是"像"，而是明确照抄骨架：

| # | 痕迹 | 证据 | 复刻对象特征 |
|---|---|---|---|
| U1 | 注释直书「骨架 1:1 复刻」 | `WorkbenchLayout.vue:7` | 44px 标题栏 + 64px 图标栏 + 212px 五步侧栏 + 工作区 |
| U2 | 伪装 Windows 桌面窗口 | `WorkbenchLayout.vue` 的 `.win-btns`（`— □ ×`）、`.titlebar` | 桌面客户端外观，非 Web 应用 |
| U3 | 五步竖向编号侧栏 + 连接线 | `.steps` / `.step .num` / `::after` | 参考软件流程树 |
| U4 | 深空蓝科技风 | `theme.css:1`「深空蓝科技」、蓝紫渐变 `--grad`、辉光 `--glow`、重阴影 | 与参考软件同质感 DNA |
| U5 | 密集工具风排版 | `steps.css:2`「基准 13px / 字重 500 / 与草样逐值一致」、29 字段一屏铺满 | 参考软件「全程简洁」的密集表单 |
| U6 | Dock 式图标导航 | `.rail` 64px 纯图标栏 | 参考软件左侧图标栏 |
| U7 | 多处「复刻 / 草样 / p0-step1.html / 4.0 宗旨」措辞 | 12 个 `.vue`/`.css` 文件头部注释 | 复刻关系写进源码 |
| U8 | 五步命名照搬 | 「文案仿写 / 标题话题 / 音频视频 / 视频剪辑 / 发布上传」 | 参考软件菜单名 |

**结论**：仅换配色不足以「摆脱影子」，必须改变**骨架结构**（去掉伪桌面窗口、去掉左侧双栏、改横向流程轴）、**信息密度**（渐进披露）、**排版语言**（编辑排版式字号层级）、**组件质感**（去渐变/辉光/重阴影）。

---

## 二、原品牌信息清单（任务 2）

### A 类 · 对外可见，必须清零（UI / 页面 / 标题 / 图标）
| # | 内容 | 位置 | 处置 |
|---|---|---|---|
| A1 | `口播智能体 4.0`（产品名，含原版本号） | `WorkbenchLayout.vue:64`、`LoginPage.vue:85` | 换自有名，集中到 `brand.ts` |
| A2 | `爆款口播视频智能体` | `webapp/index.html:6`、`app/web_dist/index.html:6`、`SettingsPage.vue:87` | 同上 |
| A3 | `星际控制台` | `WorkbenchLayout.vue:67` | 删除（伪控制台下拉） |
| A4 | `灵感成片，获客有凭`（原 slogan） | `LoginPage.vue:94` | 换原创 tagline |
| A5 | `注册口播智能体账号` | `LoginPage.vue:118` | 换自有名 |
| A6 | **原品牌 logo**：深蓝六边形镂空图形 | `icons/创舰.png`、`创舰1.png`、`source.png`、`app.png`、`app.ico`（同一图形 5 份） | 换自有 SVG logo；原文件隔离 |
| A7 | `manifest.json` 的 `"source": "C:\\qiboshi (只读导入)"` | `app/static_media/manifest.json:2` | 改中性来源说明 |
| A8 | `创舰` 作为素材名/id/url 暴露在 `/api/media` 列表 | `manifest.json:319-336` | 从公开清单移除 |
| A9 | `app/routers/media.py` 注释含 `C:\qiboshi 导入` | `media.py:4` | 中性化 |
| A10 | `app/services/example_runner.py` 示意标题「爆款口播」 | `example_runner.py:37` | 改中性演示文案 |
| A11 | 注释里的「复刻 / 4.0 / 草样 / 春日式 / MiniMax 复刻」等 | 12+ 文件 | 改为中性设计/技术描述 |

### B 类 · 运行时对外暴露的原产品线名（落库 / API 返回 / 产物元数据）
| # | 内容 | 位置 | 处置 |
|---|---|---|---|
| B1 | `engine_source: "metahuman4"` | `asr.py` / `tts.py` / `avatar.py` | 中性化 `compat`，同步断言与文档 |
| B2 | `engine: "metahuman4/…（4.0 复用）"` | 同上 + `rewrite.py` `prompt_tag` | 中性化 |
| B3 | `source: "metahuman4/prompt1…"` | `compliance.py`、`m40_style.py`、`editor.py` | 中性化 |
| B4 | 硬编码原厂商安装路径 `C:\qiboshi\4.0\MetaHuman-V2\…\KrLongAI.exe` | `m40.py:169-170` | 移除硬编码，改为环境变量指定 |
| B5 | `KrLongAI` / `MetaHuman-V2` 出现在随包源码注释 | `m40.py` / `engines.py` / `avatar.py` / `asr.py` / `m40_style.py` / 提示词文档 | 中性化；历史 ADR 保留溯源但注明「不随包」 |
| B6 | `DEFAULT_AVATAR = "站立测试数字人.mp4"`（原产品默认形象名） | `m40.py:36` | 改中性默认或留空由配置驱动 |
| B7 | `127.0.0.1:35005` 端口 | 多处 | **保留**（接口协议事实，非品牌标识），但文档说明为「可选兼容引擎」 |

> 判定原则：**保留功能与协议，清除品牌标识**。在线链路照常工作，但对外不再出现原产品/厂商名。

### C 类 · 授权待核的第三方素材（版权风险，非品牌标识）
| 组 | 数量 | 风险 | 处置 |
|---|---|---|---|
| C1 字体 | 5 款 | `华光俊秀体` / `联想小新潮酷体` 授权不明；`AlibabaPuHuiTi` / `AlimamaShuHeiTi`（阿里系免费商用）、`得意黑`（OFL-1.1）相对安全 | 代码字体候选**只保留免费商用三款**；逐项登记授权清单；门禁标 `unverified` |
| C2 BGM | 8 首 | 来源为外部导入，授权不明 | 登记 + 门禁 + 隔离脚本（不擅自删） |
| C3 音色样本 | 7 个 | 同上 | 同上 |
| C4 画中画视频 | 6 段 | 同上（含第三方素材画面） | 同上 |
| C5 封面模板图 | 4 张 | 同上 | 同上 |
| C6 数字人/封面示例图 | 6 张 | 含「仅供测试 不可商用」水印产物 | 同上 |
| C7 **自有素材** | `成哥坐姿.mp4` / `成哥坐姿2.mp4` / `成哥音频.m4a` / `成哥音频2.m4a` | **无风险** | **保留**，是离线 8/8 链路依赖 |

> C 类**不擅自移动/删除**（会破坏已验证功能，且授权判断需用户确认）。做法：登记清单 → `manifest.json` 标 `license` → 发布门禁 `--strict` 阻断 → 提供 `quarantine_assets.py`（默认 dry-run、`--apply` 才隔离、`--restore` 可还原）。

---

## 三、处置后的防回潮机制

1. `webapp/src/brand.ts` + `app/brand.py`：**品牌信息单点定义**，不再散落。
2. `scripts/brand_guard.py`：扫描随包目录（`app/`、`adapters/`、`webapp/src/`、`app/static_media/manifest.json`），命中 A/B 类原品牌词即报错；`--strict` 供发布门禁调用。
3. 接入 `scripts/release_gate.py`：品牌门禁 + 素材授权门禁一并纳入。
4. 新增单测验证「注入原品牌词必被拦截」。

---

## 四、不在本轮范围（须用户授权 / 外部资产）

- 真发抖音、`video_pro` 与情感实效实测（启动会动 4.0 配置）
- 合法 0.6B GGUF 随包、LGPL ffmpeg 二进制、第二台干净物理机
- C 类素材的最终删除/替换授权（本轮只做隔离能力与清单）
- 移动端（用户已拍板暂缓）
