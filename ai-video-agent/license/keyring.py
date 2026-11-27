"""本机加密存储：API Key 与激活码。

用 cryptography.Fernet，密钥由机器码派生（不落明文、不联网）。
留空保留已保存凭证（capability.json key_storage 口径）。
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Optional

from app import config
from .machine_id import machine_fingerprint

_STORE = config.DATA_DIR / "keystore.json"


def _fernet():
    from cryptography.fernet import Fernet
    key = base64.urlsafe_b64encode(
        hashlib.sha256(("yczh-keyring|" + machine_fingerprint()).encode()).digest())
    return Fernet(key)


def _read() -> dict:
    if not _STORE.exists():
        return {}
    try:
        return json.loads(_STORE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write(data: dict) -> None:
    _STORE.parent.mkdir(parents=True, exist_ok=True)
    _STORE.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                      encoding="utf-8")


def _enc(plain: str) -> str:
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def _dec(token: str) -> str:
    return _fernet().decrypt(token.encode("ascii")).decode("utf-8")


def set_secret(name: str, value: str) -> None:
    """留空表示「保留已保存凭证」，不覆盖。"""
    if value == "":
        return
    data = _read()
    data[name] = _enc(value)
    _write(data)


def get_secret(name: str) -> Optional[str]:
    token = _read().get(name)
    if not token:
        return None
    try:
        return _dec(token)
    except Exception:
        return None


def has_secret(name: str) -> bool:
    return name in _read()


def key_name(provider: str) -> str:
    return f"api_key.{provider}"


def save_api_key(provider: str, key: str) -> None:
    set_secret(key_name(provider), key)


def get_api_key(provider: str) -> Optional[str]:
    return get_secret(key_name(provider))


def save_license(code: str) -> None:
    set_secret("license_code", code)


def get_license() -> Optional[str]:
    return get_secret("license_code")


# ---- 产品内置 LLM（4.0 wordService=0 平台代付同款「客户零配置」位） ----
# 由厂商打包工具写入；代码与仓库里不落任何明文凭证。
BUILTIN_LLM_NAME = "builtin_llm"


def save_builtin_llm(base_url: str, api_key: str, model: str) -> None:
    """厂商打包时注入内置 LLM 配置（三项齐全才写入，避免半套配置误启用）。"""
    if not (base_url and api_key and model):
        return
    set_secret(BUILTIN_LLM_NAME, json.dumps(
        {"base_url": base_url, "api_key": api_key, "model": model},
        ensure_ascii=False))


def get_builtin_llm() -> Optional[dict]:
    raw = get_secret(BUILTIN_LLM_NAME)
    if not raw:
        return None
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else None
    except Exception:
        return None
