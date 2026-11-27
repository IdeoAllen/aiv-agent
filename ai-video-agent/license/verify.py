"""管理员激活码 · Ed25519 离线验签（节点画布版 v2.0）。

依据 ADR-0001 §6.3：
- 机器码改由 machine_id.machine_fingerprint()（CIM）提供，删 `*` 万能码、
  删 platform.node()/getpass.getuser()/platform.processor()。
- 补 expire_at 本地时钟校验（不联网对时）。
- E1–E5 结构化错误码。
- 公钥由 scripts/build_public_key.py 构建期注入，替换 __BUILD_TIME_PUBLIC_KEY__；
  占位公钥时拒绝验真码。

硬边界：不做每 5 秒联网复核 / 凭证刷新 / 运行期心跳。全程离线、不发请求。
"""
import base64
import json
from datetime import datetime
from typing import Optional, Tuple

from .machine_id import machine_fingerprint

# 构建期由 scripts/build_public_key.py 注入；占位值一律拒绝
PUBLIC_KEY_B64 = "aInBxrhijDknajLx0VxYWyuSVq2T8OE/k20e7t9034A="

REQUIRED = ("license_id", "machine_fp", "role", "tier",
            "issued_at", "expire_at", "features")

ERROR_CODES = {
    "E1": "激活码格式不正确",
    "E2": "激活码签名无效",
    "E3": "此激活码已绑定其他设备",
    "E4": "激活码已过期",
    "E5": "需要管理员激活码",
}


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def parse(code: str) -> Tuple[dict, bytes, str]:
    """返回 (payload, signature, payload_b64_raw)。payload_b64_raw 用于验签原文。"""
    payload_b64, sig_b64 = code.strip().split(".", 1)
    payload = json.loads(_b64d(payload_b64).decode("utf-8"))
    return payload, _b64d(sig_b64), payload_b64


def validate_shape(payload: dict) -> Optional[str]:
    missing = [k for k in REQUIRED if k not in payload]
    if missing:
        return "E1"
    if payload.get("role") != "admin":
        return "E5"
    return None


def verify(code: str) -> Tuple[bool, str, dict]:
    """返回 (ok, 中文提示, payload)。payload['error_code'] 带 E1–E5。全程离线。"""
    result: dict = {}
    try:
        payload, sig, raw = parse(code)
        result = dict(payload)
    except Exception:
        result["error_code"] = "E1"
        return False, ERROR_CODES["E1"], result

    err = validate_shape(payload)
    if err:
        result["error_code"] = err
        return False, ERROR_CODES[err], result

    # E3 机器码（不再接受 '*' 万能码）
    if payload.get("machine_fp") != machine_fingerprint():
        result["error_code"] = "E3"
        return False, ERROR_CODES["E3"], result

    # E4 本地时钟过期校验
    try:
        exp = datetime.fromisoformat(str(payload["expire_at"]).replace("Z", "+00:00"))
        if exp.tzinfo is not None:
            exp = exp.astimezone().replace(tzinfo=None)
        if datetime.now() > exp:
            result["error_code"] = "E4"
            return False, ERROR_CODES["E4"], result
    except Exception:
        result["error_code"] = "E1"
        return False, "激活码有效期格式不正确", result

    if PUBLIC_KEY_B64.startswith("__"):
        result["error_code"] = "E2"
        return False, "尚未写入正式公钥（构建期注入）", result

    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY_B64))
        pub.verify(sig, raw.encode("ascii"))       # 对 payload_b64 原文验签
    except Exception:
        result["error_code"] = "E2"
        return False, ERROR_CODES["E2"], result

    return True, "激活成功", result
