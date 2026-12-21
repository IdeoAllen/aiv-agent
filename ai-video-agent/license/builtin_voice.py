"""本地算力版内置「声音复刻」凭证（只解锁百炼 CosyVoice 声音复刻）。

为什么单独一个槽位，而不是写进 keystore.json：
  - ``keystore.json`` 用**机器码派生**的密钥加密，打包机写入的密文到了客户机
    根本解不开，内置凭证必须用产品级固定盐加密才能跨机读取；
  - 这张 Key 只允许被**声音复刻**链路读取（``adapters/cloud/tts.py`` 的克隆
    分支与 ``scheduler._clone_channel``），LLM 改写 / 云语音库合成 / 唇形等
    其它云能力一律读不到它 —— 这就是「只用于声音复刻」的授权边界。

文件由发行包构建脚本（``工程底座/发行包/_make_local_edition.py``）生成，
源码树里不存在；格式：

    {"v": 1, "provider": "dashscope", "salt": "<hex>", "key_enc": "<fernet>"}

没有该文件时所有函数恒为空 / False，工程版与云端版逐字零回归。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Optional

# 产品级固定盐前缀：与机器码无关，密文因此可跨机解密（这是内置凭证的前提）。
_PEPPER = "yinian-builtin-voice|"
_FILE_NAME = "builtin_voice.json"
_cache: Optional[dict] = None


def _file() -> Path:
    return Path(__file__).resolve().with_name(_FILE_NAME)


def _fernet(salt: str):
    from cryptography.fernet import Fernet
    raw = hashlib.sha256((_PEPPER + salt).encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def _load() -> dict:
    global _cache
    if _cache is not None:
        return _cache
    p = _file()
    if not p.is_file():
        _cache = {}
        return _cache
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        _cache = d if isinstance(d, dict) else {}
    except Exception:
        _cache = {}
    return _cache


def provider() -> str:
    """内置凭证所属渠道；未内置返回空串。"""
    return str(_load().get("provider") or "").strip().lower()


def key(want: str = "dashscope") -> str:
    """读取内置凭证（仅当渠道匹配）；没有 / 解密失败一律返回空串。"""
    d = _load()
    if str(d.get("provider") or "").strip().lower() != str(want or "").strip().lower():
        return ""
    token, salt = str(d.get("key_enc") or ""), str(d.get("salt") or "")
    if not token or not salt:
        return ""
    if os.environ.get("AIV_DISABLE_BUILTIN_VOICE", "").strip():
        return ""
    try:
        return _fernet(salt).decrypt(token.encode("ascii")).decode("utf-8").strip()
    except Exception:
        return ""


def available(want: str = "dashscope") -> bool:
    return bool(key(want))


def write_builtin(dst: Path, api_key: str, want: str = "dashscope") -> bool:
    """构建期写入内置凭证（调用方只在**打包机**上运行）。

    用随机 salt + 产品级固定盐加密后落盘；返回值表示是否写入成功，
    空 Key 直接跳过（宁可不内置，也不写半套配置）。
    """
    k = str(api_key or "").strip()
    if not k:
        return False
    salt = os.urandom(16).hex()
    token = _fernet(salt).encrypt(k.encode("utf-8")).decode("ascii")
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(
        {"v": 1, "provider": want, "salt": salt, "key_enc": token},
        ensure_ascii=False, indent=2), encoding="utf-8")
    return True
