"""把「文案改写 / 标题话题」的大模型切到火山方舟（开发验证工具，不进产品包）。

务必用发行包自带 runtime 运行（自带 cryptography / openai 依赖）：

  runtime\\python.exe 工程底座\\切换到火山.py --status
  runtime\\python.exe 工程底座\\切换到火山.py --check  <ARK_API_KEY>
  runtime\\python.exe 工程底座\\切换到火山.py <ARK_API_KEY>
  runtime\\python.exe 工程底座\\切换到火山.py --rollback --yes

红线：
- Key 只从命令行或环境变量 ARK_API_KEY 读取，绝不写文件、绝不进日志/仓库。
- 写入前必须真实调用 chat/completions 成功；无效 Key 一律拒绝写入
  （否则开会点「改写」只会得到 401，比明确报错更糟）。
- 百炼 Key 不删除：无有效火山 Key 时自动回落，双保险，不耽误演示。
- rollback 只删火山 Key 一条，需显式 --yes，且先备份 keystore。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "工程底座" / "发行包" / "一念口播智能体"
if not PKG.exists():
    PKG = ROOT / "工程底座" / "发行包" / "爆款口播智能体"  # ADR-0085 兼容存量旧名包
SERVER = PKG / "server"
ARK = "https://ark.cn-beijing.volces.com/api/v3"
MODEL = "doubao-seed-2-0-mini-260428"

os.environ["AIV_DATA_DIR"] = str(PKG / "data")
os.environ.setdefault("AIV_LLM_PREFER", "cloud")
sys.path.insert(0, str(SERVER))

from license import keyring          # noqa: E402
from adapters.local import engines   # noqa: E402


def _mask(k: str) -> str:
    return (k[:6] + "..." + k[-4:]) if len(k) > 12 else "***"


def verify(key: str) -> tuple[bool, str]:
    """真实调用一次最小 chat 请求：同时验证 Key 有效 + 型号已开通。"""
    body = {
        "model": MODEL,
        "messages": [{"role": "user", "content": "回复两个字：可用"}],
        "max_tokens": 16,
        "temperature": 0.7,
    }
    req = urllib.request.Request(
        ARK + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + key,
                 "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode("utf-8", "replace")
        d = json.loads(raw)
        text = d.get("choices", [{}])[0].get("message", {}).get("content", "")
        return True, f"HTTP 200 / 回复 {text!r}"
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(raw)["error"]["message"][:220]
        except Exception:
            msg = raw[:220]
        hint = ""
        if "model" in msg.lower() or "开通" in msg or "not found" in msg.lower():
            hint = "  → 请到方舟控制台「开通管理」勾选 " + MODEL
        return False, f"HTTP {e.code} / {msg}{hint}"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:200]}"


def status() -> None:
    cfg = engines.resolve_llm()
    if not cfg:
        print("当前：无任何可用 LLM（改写会明确报错）")
        return
    print("当前生效：", cfg["provider"], "/", cfg.get("model"))
    print("  base_url:", cfg.get("base_url"))
    print("  火山 Key:", "已配置" if keyring.get_api_key("volcengine") else "未配置")
    print("  百炼 Key:", "已配置(兜底)" if keyring.get_api_key("dashscope") else "未配置")


def rollback() -> None:
    if "--yes" not in sys.argv:
        print("拒绝执行：rollback 需显式加 --yes（只删除火山 Key 一条，百炼保留）")
        return
    p = keyring._STORE
    if p.exists():
        bak = p.with_name(p.name + ".bak_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
        bak.write_bytes(p.read_bytes())
        print("已备份 keystore ->", bak.name)
    data = keyring._read()
    if "api_key.volcengine" not in data:
        print("火山 Key 本来就不存在，无需回滚")
    else:
        del data["api_key.volcengine"]
        keyring._write(data)
        print("已删除火山 Key，回落到：", end="")
        status()
        return
    status()


def main() -> int:
    args = sys.argv[1:]
    if "--rollback" in args:
        rollback()
        return 0
    if "--status" in args or not args:
        status()
        return 0

    key = os.environ.get("ARK_API_KEY", "").strip()
    for a in args:
        if not a.startswith("--"):
            key = a.strip()
            break
    if not key:
        print("用法：切换到火山.py <ARK_API_KEY> | --check <KEY> | --status | --rollback --yes")
        return 2
    print("待验证 Key:", _mask(key))
    ok, detail = verify(key)
    print("鉴权结果:", detail)
    if not ok:
        print("拒绝写入：Key 未通过真实鉴权，keystore 保持不变。")
        print("请到方舟控制台「API Key 管理」复制完整 Key（并在「开通管理」勾选现役型号）。")
        return 1
    if "--check" in args:
        print("--check 模式：仅验证，未写入。")
        return 0

    keyring.save_api_key("volcengine", key)
    cfg = engines.resolve_llm()
    if not cfg or cfg["provider"] != "volcengine":
        print("写入后解析异常，请执行 --rollback --yes 回退")
        return 1
    print("写入成功，本进程解析：", cfg["provider"], "/", cfg.get("model"))
    print("明文 Key 未落盘、未入库；百炼 Key 保留作兜底。")
    print()
    print("注意：若 8765 服务是本改动前启动的旧进程，仍加载旧模块（百炼在前），")
    print("      光写入 Key 不会自动切过去。请关闭窗口后重新双击 一念口播智能体.exe（存量旧名包为 叙影.exe），")
    print("      或重启后端，新进程才会按「火山优先」解析。重启后用 --status 复核。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
