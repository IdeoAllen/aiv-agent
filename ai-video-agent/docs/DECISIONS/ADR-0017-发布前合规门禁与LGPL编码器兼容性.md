# ADR-0017 · 发布前合规门禁与 LGPL 编码器兼容性

- 日期：2026-11-26
- 状态：**已定版**
- 关联：ADR-0013（本地优先/自带权重）、ADR-0015（本地离线自足收官）、`docs/本地权重许可证核对表.md`
- 触发：用户「继续」——在 #64–#73 全部闭环、动作泛化实测闭环后，继续推进「发布前置阻塞」中最容易做实的一项

---

## 一、背景：一句「换 LGPL 就好」其实是错的

ADR-0015 与交付清单把 green 包发布的前置阻塞写成「换 BtbN LGPL 构建，成本最低」，
许可证核对表甚至写了「本产品只用 `pcm_s16le` / ASS 烧录 / 首帧抽取，
不需要 GPL 专属编码器」。

本轮逐行核对 ffmpeg 调用点，发现**这两处结论都不成立**：

```
adapters/local/avatar.py:110   "-c:v", "libx264", "-preset", "veryfast", "-crf", "21"
adapters/local/editor.py:189   "-c:v", "libx264", "-preset", "veryfast", "-crf", "21"
adapters/local/editor.py:222   "-c:v", "libx264", "-preset", "veryfast", "-crf", "23"
```

`libx264` 是 **GPL 专属编码器**，LGPL 构建里根本不存在。只替换 exe 的结果是
`Unknown encoder 'libx264'`，avatar / editor 两条合成链路同时挂掉 ——
「合规风险已解决」是假的，实际是把合规问题换成了功能故障。

**认账更正**（已同步改入许可证核对表）：换 LGPL 必须同时换编码器参数。

---

## 二、决策

### D1. 编码器可配置，默认行为逐字不变

`engines.py` 新增 `ffmpeg_vcodec()` / `ffmpeg_video_opts(crf)`：

- 默认 `AIV_FFMPEG_VCODEC=libx264`，返回与历史**完全一致**的参数
  `-c:v libx264 -preset veryfast -crf N -pix_fmt yuv420p`；
- 设为 `mpeg4` / `libopenh264` 等 LGPL 编码器时，自动改用 `-b:v 3500k`
  —— 这些编码器不接受 `-preset` / `-crf`，硬传会失败；
- 运行时读环境变量（延续 ADR-0015 修掉的「模块级常量固化」教训）。

三处硬编码替换为 `engines.ffmpeg_video_opts(21|23)`。

### D2. 合规提醒升级为发布时真正会拦住的门禁

新增 `scripts/release_gate.py`，**只读**：不下载、不安装、不改环境、不碰 4.0 / 桌面。

| 检查 | 方法 | 硬阻断 |
|---|---|---|
| ffmpeg 许可证 | 解析 `-version` 的 `configuration:` 行，判 `nonfree` / `gplv3` / `gplv2+` / `lgpl` / `unknown` | 非 LGPL 或未判定 |
| 编码器可用性 | `-encoders` 实测当前 `vcodec` 是否存在，并给出 LGPL 候选 | 不存在 |
| 黑名单权重 | 只扫随包目录 `app/adapters/license` 的模型文件名 | 命中即阻断 |
| 随包 GGUF / llama_cpp | 存在性 + `importlib` | 警告（允许客户机自备后端） |
| 运行时 / 4.0 禁用 / 干净物理机 | `find_spec`、环境变量、固定提醒 | 警告 |

`--strict` 有硬阻断即 `exit 1`；`--allow-gpl` 供开发期把 GPL 降为警告；
`--ffmpeg <path>` 可检查任意候选 LGPL 构建；`--plan` 输出替换步骤与环境变量片段。

### D3. 门禁接进 green 包打包入口

`green_package_poc.py` 的 `audit()`：

- 删掉 `hard_blocks` 里**硬编码**的「本机 ffmpeg 为 GPLv3」结论，改为调门禁取实时结果；
- 顺带修 `BUNDLE` 里 `app` 与 `app/web_dist` 重复列示（计数早已去重，展示仍重复）；
- 新增 `--gate-strict`，打包脚本可直接用退出码拦住不合规构建。

---

## 三、实证（本轮实跑，非推测）

| 项 | 结果 |
|---|---|
| 本机门禁 | `BLOCKED`：`gplv3`，flags `--enable-gpl,--enable-version3`；`libx264` 可用；LGPL 候选 `mpeg4/libx264/libx265` |
| `--strict`（默认机器） | `exit 1`（预期，证明门禁真会拦） |
| `--strict --allow-gpl` | `exit 0`（开发期放行通道有效） |
| `green_package_poc.py --audit --gate-strict` | `exit 1`，`hard_blocks` 首条改为实时判定结果 |
| 换 LGPL 但忘改编码器（单测注入） | 阻断，提示「当前编码器 libx264 在该构建中不存在」 |
| 换成 LGPL + `mpeg4`（单测注入） | `ok=True`，`vcodec_available=True` |
| 单测 | **90/90 OK**（原 72 + 本轮 18） |
| 全量 `py_compile` | OK |
| `npm run build` | ✓（StepPage 61.94 kB） |
| 隔离离线全链路复验 | `green_package_poc.py --simulate` → boot 3.1s、`offline_4_0=True`、**8/8 ALL OK**、成片 4.54MB / 封面 795KB 可下载 |

最后一项是关键：默认 `libx264` 参数与新函数生成结果一致，avatar / editor
两条真实 ffmpeg 合成链路没有被这次改造破坏。

---

## 四、后果与边界

- **已闭环**：合规风险从「文档一句话」变成「可执行阻断」；LGPL 替换路径有了
  明确的配置与验收步骤，不再有隐藏的功能故障。
- **仍未闭环（外部资产 / 法务，非代码）**：LGPL ffmpeg 二进制尚未获取并随包；
  随包 GGUF 未落地；干净物理机 / CPU 跨平台未验；ffmpeg 判定基于 `-version`
  标记，属工程核查**非法律意见**，正式交付仍须法务复核。
- **不承诺**：换了 LGPL 构建后成片画质 / 体积与 x264 完全一致。
  `mpeg4` 是兼容性优先的兜底，正式包应优先选带 `libopenh264` 的 LGPL 构建，
  并按 `--plan` 的 step_5 重跑 E2E 对比。
- 用户 18770 服务与 4.0 35005 配置全程未改；隔离实例由脚本自行启停。

## 五、建议的打包检查（可直接抄进 CI）

```bash
python scripts/release_gate.py --allow-gpl            # 开发期看报告
python scripts/release_gate.py --strict               # 发布前必须 exit 0
python scripts/green_package_poc.py --audit --gate-strict
python scripts/green_package_poc.py --simulate        # 离线 8/8
```
