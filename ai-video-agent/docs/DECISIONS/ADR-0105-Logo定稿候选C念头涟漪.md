# ADR-0105 · Logo 定稿为候选 C「念头涟漪」并全量替换品牌触点

- 日期：2026-12-03 17:19–17:3x
- 触发：ADR-0104 第 7 条「重新设计个 logo，要有切合产品作用本身，有时间冲击力，辨识度高」，owner 先选「先给 3 个候选稿再选」；本轮 owner 回复「**选C**」定稿。
- 前置：ADR-0026「品牌标识唯一真源」、ADR-0085 更名（一念 / YINIAN）、ADR-0104。
- 性质：**自有品牌视觉定稿**，不属于 4.0 技术复刻范围；界面元素 / 表 / 引擎 / 契约 / DB 零改动。

## 一、决策

定稿 **候选 C「念头涟漪」** 为「一念」唯一正式标识，几何口径：

| 图元 | 含义 | 规格（48×48 网格） |
| --- | --- | --- |
| 三层同心涟漪 | 一念起、随时间扩散、层层成片（时间冲击力） | r=19/14/9，线宽 1.6/2.0/2.6，朱砂 `#B23A2E`，透明度 .40/.68/1.0 |
| 中心麦克风剪影 | 口播本体（一个念头被讲出来） | 头 x21 y16 w6 h11 rx3 + U 形弧 `M17.5 25 Q24 31.5 30.5 25` + 杆 `M24 29.5 V33`，墨色 `currentColor` |
| 顶部朱砂念点 | 起念 / 成片落点 | cx24 cy10 r1.9 |

沿用 ADR-0026 架构：只改 `工程底座/发行包/桌面窗口/make_brand.py` **一处几何真源**，由脚本同源产出全部 SVG / ICO / PNG / 预览图，不散改各包文件。

## 二、唯一真源改造（`make_brand.py`）

- 几何常量从 `FRAME_A/FRAME_B/WAVE/DOT` 换成 `RINGS / MIC / ARC / STEM / DOT / STROKE_W`；新增 `_rgba()`、`_bezier()`。
- `_paths(ink)` 由「取景框 + 声波」改为「三层涟漪 + 麦克风 + 朱砂念点」，仍保持单色主标传 `currentColor`、带底图标传 `INK` 的双口径。
- `_pillow_render()` 同步改为按同一组坐标画椭圆环 / 圆角矩形 / 贝塞尔采样折线 / 圆点，保证 cairosvg 缺失时位图与 SVG 严格同源。
- `svg_mono()` / `svg_icon()` / `svg_lockup()` / `make_ico()` / `render()` / `main()` 签名与产物清单**一字未改**。
- 顺手修品牌预览图里 ADR-0085 更名残留：组合标拉丁字 `X U Y I N G` → `Y I N I A N`，底部设计说明改为涟漪口径（仅交付展示图，不进产品包）。

## 三、同步清单（26 条，逐处 md5 校验全等）

| 目标 | 文件 | 作用 |
| --- | --- | --- |
| 源仓 `webapp/public/brand` | logo.svg / favicon.svg / logo-lockup.svg | 前端真源 |
| 源仓 `app/web_dist/brand` + 三包 `server/app/web_dist/brand` | 同上 ×4 处 | 运行态静态资源 |
| `桌面窗口/brand` | 上述 3 SVG + app-icon.svg + app.ico + logo.png | 共享品牌资产 |
| 两个桌面包 `resources/app/brand` | 6 文件 | 窗口 / 启动页 / exe 图标资源 |
| 两个桌面包 `resources/app/app.ico` | 1 文件 | 兼容早期组装包路径 |
| `工程底座/发行包/brand-preview.png` | 1 文件 | 品牌规范预览（仅交付展示） |

**零改动**：`brand.ts`（logo/favicon 引用路径不变）、`webapp/index.html`（favicon link 不变）、`splash.html`（引用 `brand/app-icon.svg` 不变，内容替换后自动生效）、`main.cjs`（ICON 常量不变）、前端其它源码、后端 py、DB、表、契约、`/classic/`、`_reference/`、`_构建清理暂存/`。

## 四、验证（全 PASS）

- `npm run build`：vue-tsc 0 错误，4.92s；入口 hash **未变** `index-BGRVvQJh.js`（本轮零源码改动，只换 public 资源）。
- 同步：26 条，`web_dist/brand` 4 处 ×3 文件、桌面包 3 处 ×6 文件、`app.ico` 3 处，共 **10 组 md5 全等**。
- 三包 `server` **199 文件 / 0 差异**；四处 `web_dist` 各 **31 文件**。
- 四门禁：brand（Tier1 0）/ contract（66·59）/ template_plugin（24·24）/ release（主包 + 本地算力版，HARD 0 · WARN 4）全 PASS。
- 运行态：`/health` `/` `/classic/` `/brand/logo.svg` `/brand/favicon.svg` `/brand/logo-lockup.svg` 全 200；`/brand/logo.svg` 含 r=19/14/9 涟漪、无「取景框」；模板契约 `source=plugins`、7 套 clip 全 `pip=False`（未受品牌替换影响）。
- Playwright + Edge 真浏览器 **16/16 PASS**：工作台顶栏 logo `naturalWidth=150` 且 src=`/brand/logo.svg`、favicon link 正确、切到「墨夜」主题后仍渲染、登录页 logo 渲染、启动过渡页 `img.glyph` 渲染、`page_errors=[]`；截图 5 张 + 交付拼板。
- 备份：`工程底座/ADR0105_Logo定稿备份_20261203_172200/` 40 文件 + `备份清单.md5`，按相对路径覆盖即可 100% 还原。

## 五、边界与遗留（如实登记）

1. **已发行 exe 二进制内嵌图标未重刷**：本轮不重打包（红线）；窗口 / 任务栏图标由 `resources/app/brand/app.ico` 生效，下次重打包自动带入新图标。
2. **深色主题对比度偏低（既有现象，非本轮回归）**：外部 `<img>` 引用的 SVG 是独立文档，`currentColor` 不继承宿主 `color`，墨色麦克风主体在「墨夜 / 竹青」深底上偏暗（换标前的取景框同样是墨色线条，现象一致）。纸白主题清晰。若需随主题反色，需 owner 点头另起一轮（纯 CSS `filter` 一行，界面元素零新增）。
3. **cairosvg 本机不可用**：位图 ICO / PNG / 预览按脚本既有 Pillow 兜底由同一 48×48 坐标渲染，与 SVG 同源；16px 缩放矩阵已目视可辨。
4. 未重打包、未真发、未重拍 18 张 UI 截图；本会话 GUI/Electron 层未 spawn 后端，8765 沿 ADR-0103/0104 同口径由 `main.cjs` 完整 env 精确拉起，交付唯一正式入口仍是 `启动系统.bat`。
5. 4.0 只读取证：本轮为自有品牌视觉，未改任何 4.0 参考文件。

## 六、可还原

```text
工程底座/ADR0105_Logo定稿备份_20261203_172200/
  ├─ 备份清单.md5
  ├─ 工程底座/发行包/桌面窗口/make_brand.py、brand/*、brand-preview.png、splash.html
  ├─ ai-video-agent/webapp/public/brand/*、app/web_dist/brand/*
  └─ 工程底座/发行包/{三包}/server/app/web_dist/brand/*、{两桌面包}/resources/app/brand/*、app.ico、splash.html
```
