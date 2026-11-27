# ADR-0001 · 真·节点画布 + React 定版

- 状态：**已批准 / 生效**（2026-11-24）
- 决策人：成哥
- 本文件是「节点画布版」的**唯一有效口径**。所有被列作废的原文**保留为历史快照，不删不改**。

## 背景

此前规格、架构文档、草样均建立在「线性 5 步向导 + 去画布化」前提上
（旗博士 4.0 原版是 Vue3 + ElementPlus admin 模板）。
2026-11-24 用户拍板：产品形态改为**真·节点画布**，参照春日画布 ChunriCanvas 的配置灵活度，
并明确分期与双模边界。新旧方向相反，须显式声明作废，避免后续开发误用旧结论。

## 决策（最高优先级，覆盖一切旧结论）

| 项 | 定版 |
|---|---|
| 产品形态 | 真·节点画布（拖拽连线工作流） |
| 画布自由度 | 预设为主 + 可自由扩展：默认 8 环节完整管线，进阶用户可自由增删节点/分支/编组 |
| 前端框架 | React 19 + `@xyflow/react` 12.12.1 + Vite 6 + zustand 5 + TS 5.8 |
| 分期 | 一期 Windows 桌面端；二期 Electron 薄壳 + 真实出片 + 小程序伴侣端 |
| 双模算力 | Windows 支持 local/cloud；小程序恒为 pure API client，永不加载本地模型 |
| 一期优先级 | 配置灵活度优先；端到端真实出片用离线示例数据占位 |
| 一期附加 | 只做管理员激活门；真实出片链路、Electron 安装包推二期 |

## 作废清单（结论作废，文件保留）

1. `C:\Users\43594\.workbuddy\plans\radiant-aurora-babbage-MNrbCcEm.md`
   §12.3「明确不吸收：无限画布 / 1000 节点 / 连线 / 打组」、§12.4 去画布化词表。
   → 现改为**主动吸收**节点画布、连线、编组、无限画布。
2. `docs\系统架构与功能架构设计.md`
   §7.5（L336「六态，去画布化」）→ 六态**下沉到 node_runs**，不再去画布化；
   §7.8（L382「全局单 worker 串行不变」）→ 保留单 worker，但改**按拓扑序**执行；
   L439「春日画布 1.4GB 厚壳的反例」→ 现改为参照其编排引擎（厚壳仍不吸收，一期无壳）。
3. `docs\终端框架技术分析与借鉴.md`
   L33「一期即上薄壳」→ 改**二期**上 Electron 壳，一期 FastAPI + 浏览器；
   L102/L105 Vue3 结论 → 改 React 19。
4. `preview\p0-step1-v2.html` `data-step="1..5"`（L496–L509）线性向导骨架作废；
   其 CSS 三主题、gateMask、cfgMask、服务卡三态、AUDIT 49 项**留用迁移**。
5. `adapters\contracts\model.py` `STAGES` 固定六元组、`jobs.stage` 单字段语义作废
   → 改任意 DAG + `node_runs.state`。
6. 旧计划 `C:\Users\43594\.workbuddy\plans\quantum-aurora-lovelace-PUrWigk-.md`
   （瘦客户端 / 平台额度代付 / 线性向导）整体作废，被本版计划覆盖。

## 弃 Vue3 的依据

Vue3 结论源自「复刻原版 UI 栈」，服务于线性向导。形态改为真·节点画布后，
选型依据变为「复刻春日画布编排引擎」：`@xyflow/react` 为 React 专属、
无同等成熟度的 Vue 移植；端口类型校验、受控图状态、编组、18 色连线必须直接吃其类型系统。
且 `12_终端框架` 骨架本身即 React 19，二期接 Electron 壳零重写。

## 工程兼容性约束（实现必须遵守）

- `Artifacts` 新增 `graph_id/node_id/port/outputs/output_hash` **全部带默认值且置于尾部**，
  保证 `adapters/local|cloud` 下 10 个 `run(ctx)->Artifacts` stub **零改动**。
- `Metadata.stage` 字段名保留（兼容 stub 的 `Metadata(stage=...)`），语义放宽为填 `node_type`。
- `registry.resolve` 追加的 `node_id/graph_id` 为带默认值的可选参数，旧调用零改动；
  节点级入口为新增的 `resolve_by_node`，不改动旧函数语义。
- `capability.json` 从 v1.1 升 v2.0：6 个 `adapters` 键、providers、prompts 全部保留，
  只改 `granularity=per_node`、`ui_exposure=node_panel_visible`、
  preflight 作用域 `stage→node_type`、`quota_sufficient.enabled=false`，新增 `node_types` 段。

## 一期不做（避免误判为未完成）

真实出片链路（10 个 adapter 仍是 `NOT_IMPLEMENTED` 占位）、Electron 安装包、小程序。
`ledger.py` / `sync_queue.py` 继续 `NotImplementedError`；一期纯 BYOK 买断，`usage_units` 恒 0。
