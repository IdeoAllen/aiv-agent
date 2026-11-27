"""构建期把管理员公钥注入 license/verify.py 的 PUBLIC_KEY_B64。

用法（管理员侧，仅一次）：python scripts/build_public_key.py
之后客户端 verify.py 才能验真码；私钥始终留在 data/admin/，不进客户端产物。
"""
from __future__ import annotations

import base64
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from license import issue

VERIFY = ROOT / "license" / "verify.py"


def main() -> int:
    pub = issue.public_key_b64()
    # 基本合法性：32 字节 Ed25519 公钥
    try:
        raw = base64.b64decode(pub)
        assert len(raw) == 32
    except Exception:
        print("ERROR: 公钥非法"); return 1
    text = VERIFY.read_text(encoding="utf-8")
    new, n = re.subn(
        r'^PUBLIC_KEY_B64\s*=\s*"[^"]*"',
        f'PUBLIC_KEY_B64 = "{pub}"',
        text, count=1, flags=re.MULTILINE)
    if n != 1:
        print("ERROR: 未找到 PUBLIC_KEY_B64 声明"); return 1
    VERIFY.write_text(new, encoding="utf-8")
    print(f"OK: 公钥已注入 {VERIFY}")
    print(f"    PUBLIC_KEY_B64 = {pub[:16]}...（共 {len(pub)} 字符）")
    print("    私钥位置：data/admin/ed25519_private.pem（切勿打包进客户端）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
