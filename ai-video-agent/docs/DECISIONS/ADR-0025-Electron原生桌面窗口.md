# ADR-0025 · Electron 原生桌面窗口（非启动壳）

- **日期**：2026-11-27
- **状态**：已实施 / 已验收
- **前置**：ADR-0022（单底座）、ADR-0024（过渡层）
- **触发**：成哥否决「托盘启动壳 + 系统浏览器」——「不是启动壳，我是希望你本地窗口运行项目，
  不能影响性能和体验，实现方式借鉴爆款口播视频 4.0」。

---

## 一、形态判据

| 形态 | 判定 |
|---|---|
| 起服务 + 开系统浏览器 | **启动壳**，否决 |
| 产品本身跑在本地原生窗口里 | **原生窗口**，采用 |

「技术上能跑」不等于产品形态达标。

---

## 二、决策

### D1 · 对标 4.0 架构

取证结论：4.0 = `resources/app.asar`（Vue3/Vite 前端）+ `resources/backend/KrLongAI.exe`，
`electron/main.cjs` 用 `BrowserWindow` 承载前端，主进程守护后端。
本项目照此结构实现，不引入新框架。

### D2 · 主进程职责（`发行包\桌面窗口\main.cjs`，Electron 33.4.11）

- 单实例锁（重复双击不启第二个后端）；
- spawn 交付包内 `runtime\python.exe -m uvicorn app.main:app`（`%~dp0` 相对路径）；
- health 轮询 ready 后才显示窗口；
- 隐藏菜单栏、外链拦截（不跳系统浏览器）；
- 关窗停后端，不留孤儿进程。

### D3 · 零网络、零环境变量

窗口层由 `build_release.py::build_desktop()` 从构建机离线包解压组装，客户端不下载任何东西。
`启动.bat` 仅作命令行备用（改端口 / 看日志）。

---

## 三、不变项

- 后端 API、8765 端口、素材库、8-stage 契约 —— 不动。
- 不改 `config.json` 外部服务地址（全部清空，走包内优先）。

---

## 四、回归证据

- `release_check.py` 桌面窗口 8 项校验通过。
- `build_release.py` 7 步组装 + 依赖 import 冒烟自愈；`--desktop-only` 可只重组装窗口层。

---

## 五、遗留与已知环境问题

- 从 WorkBuddy 会话内启动 exe 需 `env -u ELECTRON_RUN_AS_NODE`（桌面端继承 `=1` 会被当 Node 跑，
  报 `bad option`）；**客户双击不受影响**。
- CDP 连真实窗口可做 DOM 断言，但 `page.screenshot()` 常被遮挡超时 → 截图改独立系统 Edge 渲染同源页面。
- 测试后只停 5.8 路径下的 `叙影.exe` 进程；5.7元乘画布 的 electron 进程绝不能碰。
