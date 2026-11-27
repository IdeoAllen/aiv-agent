# ADR-0022 · 两套 UI / 6 主题 / 1 底座

- **日期**：2026-11-26
- **状态**：已实施 / 已验收
- **前置**：ADR-0002（线性流水线定版）、ADR-0019（独立设计语言）
- **触发**：成哥要求「8765 的皮肤做成工程版」，随后明确「能不能 2 套 UI 6 个主题，一个底座」；期间曾出现 8765 + 8766 双进程双版本。

---

## 一、决策

### D1 · 单进程单端口 8765

`ai-video-agent/app/main.py` 为唯一主应用。经典 4.0 皮肤由 `app/legacy.py` 以
`importlib.util.spec_from_file_location` 把 AIAgent-clone 的 app **隔离子应用**挂载到 `/classic`。
两套项目包都叫 `app`，**禁止 `sys.path` 合并、禁止改名合并** —— 同名包隔离优于改名。

### D2 · 挂载顺序是隐形依赖

子应用挂载必须排在 SPA catch-all **之前**，否则 `/classic/*` 被 SPA 吞成首页 HTML。
另：未知 `/api` 前缀显式返回 JSON 404，非 `/api` 才回落 SPA（避免前端解析 HTML 崩溃）。

### D3 · 6 主题 / 2 套界面语言

`webapp/src/brand.ts` + `stores/session.ts` 定义两套界面语言共 6 个主题，
`data-theme` 属性 + CSS 变量 + `localStorage` 持久化。**localStorage 里的有效值原样保留**，
不因版本升级重置用户选择。主题名用「深空蓝」，禁用词门禁含「深空蓝科技」。

### D4 · 入口与鉴权

| 入口 | 鉴权 | 说明 |
|---|---|---|
| `/` | 登录 `review_v9 / ReviewV9!2026` | 工程版 6 主题 |
| `/classic/` | 免登录 | 经典 4.0 皮肤，51 条 API 在 `/classic/api/*` |

---

## 二、不变项（回归护栏）

- 业务表 / 8-stage 契约 / `config.STAGES` / 调度器 / SQLite 字段 —— 不动。
- 经典皮肤源码不做设计语言改造，只做隔离挂载。
- 两套 UI 共用同一 SQLite 库与同一份素材库；主题偏好各自持久化。

---

## 三、回归证据

- 11-26 全站验收 83 项 L0~L5；双版本收敛后无 8766 残留进程。
- 未知 `/api` GET 返回 404 JSON（非 `/api` 回落 SPA）已纳入验收断言 L0-11 / L3-06b。
- `npm run build`（含 `vue-tsc --noEmit`）与 `brand_guard.py --strict` 均 PASS。

---

## 四、遗留与取舍

- 经典皮肤保留 4.0 视觉，不跟随工程版主题；这是**产品决策**，不是漏做。
- 两套 UI 的能力真值表以 `adapters/contracts/capabilities.json` 为准，不凭界面猜测。
