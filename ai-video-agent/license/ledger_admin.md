# 发码台账与换机补发 SOP（管理员侧）

> 全程离线、私域人工闭环。Ed25519 私钥**不进客户端产物**，只在管理员机器
> `data/admin/ed25519_private.pem`。一期不做平台额度、不做联网复核。

## 0. 一次性准备（新部署时做一次）

```bat
python scripts\build_public_key.py     :: 生成密钥对 + 把公钥写进 license\verify.py
```
`build_public_key.py` 会：生成 `data/admin/ed25519_private.pem`（私钥）与
`ed25519_public.b64`（公钥），并把公钥注入 `verify.PUBLIC_KEY_B64`
（替换 `__BUILD_TIME_PUBLIC_KEY__` 占位）。**占位公钥时任何真码都会被拒（E2）**。

## 1. 正常发码流程

1. 用户下载安装后打开「激活门」页，点「复制机器码」（32 位，来自 CIM 主板/磁盘/CPU）。
2. 用户把机器码通过微信发给你。
3. 你在本机执行：
   ```bat
   python scripts\issue_code.py --machine <32位机器码> --id LIC-001
   ```
4. 把打印出的激活码微信回给用户；用户粘贴、点「激活」。
5. 台账自动记入 `data/admin/ledger.json`。用 `--list` 随时查看。

## 2. 错误码对照（用户贴错码时按此排查）

| 码 | 含义 | 处理 |
|---|---|---|
| E1 | 激活码格式不正确 | 让用户重新完整复制，勿漏字符 |
| E2 | 签名无效 / 尚未注入公钥 | 管理员确认已跑 `build_public_key.py`；或码被篡改 |
| E3 | 机器码不匹配 | 用户换机/重装了，走 §3 补发 |
| E4 | 已过期 | 重签一枚新码（`--days`） |
| E5 | 需要管理员激活码 | 签发了错误 role，重新签发 |

## 3. 换机补发 / 作废 SOP

1. 用户报新机器码。
2. 先作废旧授权，再按新机器码补发（**单次作废重签**）：
   ```bat
   python scripts\issue_code.py --revoke LIC-001 --machine <新32位机器码> --id LIC-001-B --note "换机补发"
   ```
   该命令会把 `LIC-001` 标 `revoked` 并用新机器码签发 `LIC-001-B`。
3. 旧码在新机器上验不过（E3），在旧机器上也因用户已换机不再使用；
   若需更强回收，把旧 `license_id` 加入黑名单（二期接入，一期靠人工台账）。

## 4. 机器码稳定性

`machine_id.py` 取 `Win32_BaseBoard.UUID + Win32_DiskDrive.SerialNumber +
Win32_Processor.ProcessorId`，固定盐 `yczh-admin-license-v1`，SHA256 前 32 位。
精简版 Windows / 虚拟机 / 部分 NVMe 可能返回空序列号：
- 缺失项降级为固定 `NA`（不引入易变值）；
- 三项全空时走 `_fallback_parts()`（MAC + platform.machine）；
- **不再包含** `getpass.getuser()` / `platform.node()` / `platform.processor()`，
  也不接受 `*` 万能码——避免改用户名、改主机名导致授权漂移。

## 5. 边界（一期硬约束）

- 不做每 5 秒联网复核 / 20 秒凭证刷新 / 运行期心跳；断网可验、断网续用。
- `expire_at` 用**本地时钟**校验，不联网对时。
- `ledger.py` / `sync_queue.py` 保持 `NotImplementedError`；`usage_units` 恒 0。
- 买断制：一期纯 BYOK，用户自配火山引擎/百炼 Key，平台不代付额度。
