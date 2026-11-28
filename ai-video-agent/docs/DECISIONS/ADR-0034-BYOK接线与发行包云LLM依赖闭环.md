# ADR-0034 · BYOK 接线与发行包云 LLM 依赖闭环（2026-11-28 13:35）

## 背景
ADR-0033 交付「完整可用版」后，成哥问「什么样的 key？」并给出一个自建 OpenAI 兼容端点
（`https://migofastapi.xyz/v1` + `bigmodel`）要求接入。复核配置链路时发现 **3 个隐藏断点**，
其中 2 个属于 ADR-0033 交付说明的疏漏，必须在明天开会前补上。

## 发现的三个断点
1. **界面填 Key 不生效**：「服务与模型配置」页的 `aliyun_app_key` 等输入框经 `media.ts::save()`
   写 `POST /api/media/state`（`data/media_state/state.json`），前端从不调用 `/api/models/config`；
   而 `rewrite.py::_llm_call()` → `engines.resolve_llm()` → `llm_byok()` 只读
   `license/keyring.py` 的加密 keystore。两者从未接通，ADR-0033 里「在模型配置页填 Key」不成立。
2. **交付态 runtime 缺 `cryptography`**：`keyring._fernet()` 抛
   `ModuleNotFoundError`，被 `_sync_llm_key` 之外的既有 `except Exception: pass` 静默吞掉；
   实际影响 `save_api_key()` / `save_license()` / `save_builtin_llm()` **全部写不进去**。
   之所以没暴露：干净包的默认账号与本地离线授权由 `db.py::init()` 播种（走 SQLite，非 keystore）。
   `cryptography 48` 的 `_rust.pyd` 在二进制层还需 `_cffi_backend`（cffi / pycparser）。
3. **交付态 runtime 缺云 LLM SDK**：`llm_worker.py` 用 `openai.OpenAI` 直连，包内无 `openai`；
   补齐后仍缺顶层传递依赖 `distro`，以及**只在 `chat.completions.create()` 实际请求时才加载**
   的 `jiter`（顶层 `import openai` 冒烟抓不到，必须用真实改写调用才能暴露）。

## 决策与落地
- **界面零改动**：不动 `ModelsPage.vue`，不新增任何按钮/面板/输入框。在 `app/routers/media.py`
  新增 `_sync_llm_key()`（纯 21 行插入），`post_state` 保存时把 `config.aliyun_app_key`
  幂等同步到 `keyring.save_api_key("dashscope", key)`；异常打 stderr 留痕、不阻断配置保存
  （杜绝再次静默失效）。开发态纯 LF、交付态保持既有 CRLF 与门禁净化差异。
- **构建脚本可复现**：`build_release.py::DEPS` 补
  `cryptography / cffi / pycparser / openai / distro / jiter`；`sync_deps()` 冒烟补
  `import cryptography.fernet` / `import openai, jiter` / `from openai import OpenAI`。
  二进制依赖本身按既有约定**不进 git**，由构建机 3.11 venv 复制，重新 `build_release.py` 可复现。
- **用户给的 Key 不写入产品**：实测 `POST https://migofastapi.xyz/v1/chat/completions` 返回
  `403 {"type":"client_not_allowed","message":"This API key can only be used from the Chunri Canvas desktop client."}`。
  不绕过客户端限制、不把无效凭据写进正式包（否则开会点「改写」只会得到 403，比明确报错更糟）。
  该 Key 仅用于隔离实例（8767/8768，临时 data 目录）验证链路，未落任何产品文件。

## 换 Key 的两条路径（入口已具备，无需改代码）
1. **百炼 `sk-` Key**：直接在「服务与模型配置」页 `APP_KEY` 输入框填写，即刻生效
   （`base=https://dashscope.aliyuncs.com/compatible-mode/v1`，默认模型 `qwen-plus`）。
2. **火山 / 自建 OpenAI 兼容端点**：三元组 `base_url / api_key / model` 写加密 keystore 的
   `builtin_llm`（`keyring.save_builtin_llm()`），或注入 `AIV_BUILTIN_LLM_BASE/KEY/MODEL`
   环境变量；由 `llm_builtin()` 优先于 BYOK 解析。界面不提供自定义端点输入（红线：零新增界面功能）。

## 验证
- 离线断言 13/13 PASS（空 Key 不写、加密不明文、幂等、`resolve_llm()` 走云、
  `POST /api/media/state` 触发同步、前端源码未改）。
- 交付态隔离实例综合实机 9/9 PASS：BYOK 接线 → keystore 已配置 → /text/rewrite/ →
  prompt1 → resolve_llm → llm_worker → openai SDK → **端点 403**（证明链路全通、仅 Key 被服务端拒）。
- 三门禁 PASS（brand_guard / contract_audit 66 控件 / release_check HARD 0 WARN 4 未增）；
  全站 83 项 / PASS 79 / FAIL 0 / SKIP 3 / INFO 1 / 100%。

## 诚实边界
- `state.json` 明文存配置页字段是 4.0 既有复刻形态（4.0 `app3.json` 同样明文存 wordAliAk）；
  keystore 侧为 Fernet 加密、不明文落盘。
- 改写/标题仍是唯一需外部大模型的环节，无有效 Key 时如实报错、绝不返回假文案。
- P2 末端发布 / 效果回流 / 对标再拆解仍缺，双闭环首尾未全闭合。
## 后续修正（2026-11-28 13:50，火山默认型号已归档）
- 复核火山方舟官方价目表（更新 2026-11-28）与《兼容 OpenAI SDK》文档：`LLM_PROVIDERS["volcengine"]`
  原写死的 `doubao-seed-1-6-flash-250415`（Seed 1.6 Flash，2025-04 版）已归档下线，
  不在现役在线推理列表；客户即使填了有效火山 Key 也会以「模型不存在」失败。
- 现役最省型号 `doubao-seed-2-0-mini-260428`（常规在线推理、输入 ≤32K 区间：
  输入 0.2 元/M token、输出 2.0 元/M token）已设为默认值；`AIV_LLM_MODEL` 仍可整体覆盖。
- 官方 OpenAI 兼容 `base_url` 与我方一致 `https://ark.cn-beijing.volces.com/api/v3`；
  预置推理接入点可直接用 Model ID 调用，无需创建 `ep-` 自定义接入点（小流量适用）。
- 新用户每模型 50 万 token 免费额度 +「安心体验模式」（用完自动停、不扣费），
  开会演示基本零成本；按改写一次约 2K 输入 + 1K 输出估算约 0.0024 元/次。
- 验证：离线 14/14 PASS（含 keystore 走火山时返回新型号、环境变量覆盖、包内 runtime 导入）；
  三门禁 PASS（HARD 0 / WARN 4 未增）；diff 纯 2+/1-，开发态与交付态字节一致。
- 仍不改界面：配置页只有百炼 APP_KEY 输入框，火山 Key 走 keystore / builtin 三元组注入。
## 实机接入与开会前验证（2026-11-28 14:05）
- 用户提供一把 `sk-` Key。实测：百炼 `qwen-plus` HTTP 200 正常出字；火山方舟返回 401
  `The API key format is incorrect` → 判定为**阿里百炼 Key**，非火山 Key（两者格式不同）。
- 已用发行包自带 `runtime/python.exe` + `AIV_DATA_DIR=<包>/data` 写入加密 keystore
  `api_key.dashscope`。Fernet 加密、明文不落盘；`.gitignore` 补 `**/keystore.json`
  防止 `git add -f` 误带。配置页 APP_KEY 保持空白（刻意避免明文进 `state.json`）。
- `启动.bat` 与 `叙影.exe` 的 `main.cjs` 均把 `AIV_DATA_DIR` 指向包内 `data/`，
  当前 8765 进程同路径 → **写入即生效，无需重启**；`llm_byok()` / `resolve_llm()`
  均解析到 `dashscope / qwen-plus`。
- **端到端真实改写 PASS（两条链路分别验证）**：
  ① 4.0 契约 `POST /text/rewrite/`（smart + 人设）→ HTTP 200 / 6.7s / `success:true` /
     187 字真实改写，开头「你敢信吗…」为 prompt1 黄金三秒、人设套用「老板娘 / 主厨」；
  ② 前端实际路径 `POST /api/jobs`（`from_stage=rewrite`）→ scheduler `_stage_params` →
     `rewrite.run()` → 6.1s / 169 字真实改写，隔离实例 7/7 PASS（`%TEMP%` 独立 data，
     不碰用户 app.db；只等 rewrite 产物即停服务）。
  两条均非回显、非规则引擎假文案。
- **分发安全**：`build_release.py` 的 `SKIP_NAMES` 含 `data`，重建时只放 `.gitkeep`，
  故重新构建的客户包**不含此 Key**；当前这个包带个人 Key，不要直接分发给客户。
- 明文 Key 不写入任何文档 / 仓库 / 日志；开发态 keystore（含 11-25 历史授权）未改动。
