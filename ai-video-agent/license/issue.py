"""管理员侧离线签发（Ed25519 私钥**不进客户端产物**）。

仅由 scripts/issue_code.py 在管理员机器上运行。客户端只有 verify.py 的公钥。
输出格式：base64url(payload_json) + "." + base64url(signature)
签名原文 = payload_b64 字符串本身（与 verify.parse 一致）。
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional

from app import config

ADMIN_DIR = config.DATA_DIR / "admin"
PRIVATE_KEY_PATH = ADMIN_DIR / "ed25519_private.pem"
PUBLIC_KEY_PATH = ADMIN_DIR / "ed25519_public.b64"


def ensure_keypair() -> None:
    """首次运行生成管理员密钥对（开发态；二期打包时私钥不进产物）。"""
    ADMIN_DIR.mkdir(parents=True, exist_ok=True)
    if PRIVATE_KEY_PATH.exists():
        return
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    key = Ed25519PrivateKey.generate()
    PRIVATE_KEY_PATH.write_bytes(key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption()))
    pub_raw = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw)
    PUBLIC_KEY_PATH.write_text(base64.b64encode(pub_raw).decode("ascii"),
                               encoding="ascii")


def public_key_b64() -> str:
    ensure_keypair()
    return PUBLIC_KEY_PATH.read_text(encoding="ascii").strip()


def issue(*, machine_fp: str, license_id: str, tier: str = "buyout",
          features: Optional[Dict] = None, days: int = 3650,
          role: str = "admin") -> str:
    """签发一枚管理员激活码。"""
    from cryptography.hazmat.primitives import serialization
    ensure_keypair()
    key = serialization.load_pem_private_key(
        PRIVATE_KEY_PATH.read_bytes(), password=None)
    now = datetime.now()
    payload = {
        "license_id": license_id,
        "machine_fp": machine_fp,
        "role": role,
        "tier": tier,
        "issued_at": now.isoformat(timespec="seconds"),
        "expire_at": (now + timedelta(days=days)).isoformat(timespec="seconds"),
        "features": features or {"profile": ["local", "cloud"], "buyout": True},
    }
    payload_b64 = base64.urlsafe_b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        .encode("utf-8")).decode("ascii").rstrip("=")
    sig = key.sign(payload_b64.encode("ascii"))
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{payload_b64}.{sig_b64}"
