# 模板插件规范（剪辑模板 / 封面模板）

> 适用：一念口播智能体。唯一真源 = 本目录；运行时由
> `app/services/template_plugins.py` 扫描，经 `GET /api/templates` 下发契约。

## 一、两类插件是什么

| 类别 | 用途 | 关键产物 |
| --- | --- | --- |
| `clip/` 剪辑模板 | 决定成片合成时的字幕动效、顶部标题、背景音乐、画中画、画质 | 成片 MP4 |
| `cover/` 封面模板 | **用户口播视频发布用的成品封面**的排版预设：标题字号、行数、位置、颜色、描边、装饰 | 封面 PNG（1080×1920） |

**封面模板不是产品自身海报**。样张卡上只用中性占位标题演示版式，
出图时叠的是「用户根据口播内容生成的标题」。样张与底图均为纯设计图形，
不含任何品牌名、产品名、人物肖像、第三方产品名或宣传语。

## 二、目录结构（目录即插件）

```
templates/
├── registry.json            全局默认与开关（不含模板清单）
├── README.md                本规范
├── clip/
│   ├── sys-1/plugin.json    一个剪辑模板 = 一个目录
│   ├── sys-2/plugin.json
│   └── ...
└── cover/
    ├── 墨金大字/
    │   ├── plugin.json      排版参数（唯一必填）
    │   ├── card.png         3:4 版式示意卡（进产品模板卡，810×1080）
    │   └── bg.png           9:16 纯设计底图（可选，1080×1920，无文字）
    └── ...
```

`registry.json` **不列模板清单**——模板清单就是目录扫描结果。
这样「增删一个目录」即完整增减一套模板，不需要动任何清单文件。

## 三、plugin.json 字段字典

### 通用字段

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 全局唯一；同目录名不必相同，但建议一致 |
| `kind` | `clip` / `cover` | 是 | 类别，必须与所在父目录一致 |
| `name` | string | 是 | 产品界面显示的模板名 |
| `enabled` | bool | 否 | 默认 `true`；置 `false` 即临时下架，不删目录 |
| `order` | number | 否 | 显示顺序，小的在前；缺省 999 |
| `desc` | string | 否 | 卡片副标题说明 |

### clip 专有字段

| 字段 | 说明 |
| --- | --- |
| `label` | 卡片短标签（如「模板1」）；缺省回落到 `name` |
| `visible` | 是否在界面展示；`false` 只作为内置预设保留 |
| `preset` | 是否系统内置（不可在界面删除） |
| `previewUrl` | 预览样片 URL，可指向 `/media/clip_template_previews/` 或插件内文件 |
| `params` | 渲染参数：`anim` / `quality` / `subtitleOn` / `showTitle` / `pip` / `bgm` |

### cover 专有字段

| 字段 | 说明 |
| --- | --- |
| `titleKind` | 内部排版标识，须唯一；前端与出图按它绑定（如「二字标题」） |
| `card` | 版式示意卡文件名，默认 `card.png` |
| `bg` | 纯设计底图文件名，默认 `bg.png`（可缺省） |
| `layout` | 出图参数：`size` 字号、`lines` 行数、`y[]` 逐行 y、`x[]` 逐行 x 偏移、`split` 字数规则、`color` 字色、`stroke` 描边、`shadow` 阴影 |
| `preview` | 前端实时预览参数：`fs` 字号、`ys[]` 逐行 y（与 `layout` 同源） |

`split` 支持：`single2`（取前 2 字 1 行）、`four2x2`（4 字两行各 2 字）、
`twoLine`（按权重拆两行）。新增规则在 `cover_worker.py` 的分派表扩展一处即可。

## 四、增减 SOP（不改代码、不重新构建前端）

**新增一套封面模板**
1. 在 `templates/cover/` 下新建目录，放入 `plugin.json`（照抄同类改 `id/name/titleKind/layout/preview`）。
2. 放入 `card.png`（3:4 版式示意，中性占位文字）与可选 `bg.png`（9:16 纯设计底图）。
3. 刷新页面 → 模板卡、实时预览、出图排版同时生效。

**下架 / 删除**
- 临时下架：`plugin.json` 里 `enabled: false`；
- 彻底删除：把整个插件目录移入回收站（先从 `manifest.json` / 三包同步副本确认无其它引用）。

**新增一套剪辑模板**：在 `templates/clip/` 下建目录 + `plugin.json`，
按需放预览样片；`visible: true` 即出现在界面。

**校验**：`python scripts/check_template_plugins.py`

## 五、回落与兼容（红线）

- 插件目录缺失、为空、`plugin.json` 解析失败时，发现层自动回落到内置
  `FALLBACK` 契约（7 套剪辑 + 3 套封面），保证零配置包 / 三包缺文件不白屏。
- 契约对象形状与现有 `GET /api/media/state` 的 `templates`、
  `GET /api/media/catalog` 的 `cover_templates` 完全一致，前端可平滑切换。
- `cover_worker.py` 优先用契约下发的 `layout`；取不到才回落历史版式表，
  保证历史产物逐字不变。
- 三包同步：`build_release.py` 全量复制 `app/static_media`，本目录自动进包。

## 六、禁止事项

- 禁止在样张 / 底图里放品牌名、产品名、人物肖像、第三方产品名或宣传语。
- 禁止把模板清单写进 `registry.json` 或代码常量（会破坏「增删即生效」）。
- 禁止在前端 bundle 里写死模板数量、标签、预览坐标、CSS 列数。
