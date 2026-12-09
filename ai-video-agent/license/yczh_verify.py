# -*- coding: utf-8 -*-
"""YCZH-LICENSE-V1 · 产品端验签模块（自包含 / 零依赖 / 只读）

【怎么用】把本文件整份复制到任意产品的服务端，然后：

    from yczh_license_verify import check
    ok, code, payload, msg = check(user_input_code, pid="yinian.koubo")
    if not ok:
        raise 拒绝(msg)          # msg 已是可直接展示的中文人话
    # payload["exp"] / ["tier"] / ["sn"] / ["buyer"] 可按需使用

【安全设计】
  · 本模块**只有验签能力，没有签名能力**：产品端即使被完整反编译，也造不出注册码。
  · 只内嵌固化公钥；私钥永远只留在注册机 keys/ 目录，绝不进产品包。
  · 只依赖 Python 标准库，不需要 cryptography / 联网 / 任何配置文件。

【固化声明】本文件是《规范/加密规则_YCZH-LICENSE-V1.md》的 v1 冻结快照。
禁止单独修改。算法/字段/编码/错误码必须与 core/yczh_license.py 完全一致；
规则升级须三处同步并递增 SPEC_VERSION，且新旧版本并存以保历史注册码有效。
"""
from __future__ import annotations

import base64
import datetime as _dt
import json
import re
from typing import Any, Dict, Optional, Set, Tuple

# ══════════════════════════════════════════════════════════════════
# 固化常量（与注册机 core/yczh_license.py 逐字一致）
# ══════════════════════════════════════════════════════════════════
SPEC_ID = "YCZH-LICENSE"
SPEC_VERSION = 1
ALG = "ED25519-YCZH-V1"
PREFIX = "YCZH1"
SEPARATOR = "."
PAYLOAD_FIELDS = ("v", "alg", "kid", "pid", "sn", "tier",
                  "iat", "nbf", "exp", "buyer", "mid", "note")
TIERS = ("trial", "standard", "pro", "enterprise")
PERPETUAL_EXP = "9999-12-31T23:59:59Z"
DEFAULT_KID = "master-2026"

# 固化主公钥（master-2026）。指纹 A8E36E2EC52FBAF1，允许多个 kid 并存以便平滑轮换。
PUBLIC_KEYS = {
    "master-2026": bytes.fromhex(
        "294caf2ebdd7a8a8dd277c0c5289644ab896b3be4092c8e34b35ccf9bdd7d0c6"
    ),
}

ERR = {
    "OK": "授权有效",
    "E_FORMAT": "注册码格式不正确",
    "E_VERSION": "注册码规则版本不受支持，请升级产品",
    "E_ALG": "注册码算法不匹配",
    "E_SIGN": "注册码签名无效（可能被篡改或不是本系统签发）",
    "E_PAYLOAD": "注册码内容缺失或非法",
    "E_PID": "此注册码不适用于本产品",
    "E_KID": "此注册码的密钥版本不受支持",
    "E_NOT_YET": "注册码尚未到生效时间",
    "E_EXPIRED": "注册码已过期，请续费",
    "E_MID": "此注册码已绑定其他设备",
    "E_REVOKED": "此注册码已被停用",
}

# ══════════════════════════════════════════════════════════════════
# Ed25519 验签（RFC 8032，纯标准库；仅保留验证所需部分）
# ══════════════════════════════════════════════════════════════════
_Q = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493


def _H(m: bytes) -> bytes:
    import hashlib
    return hashlib.sha512(m).digest()


def _inv(x: int) -> int:
    return pow(x, _Q - 2, _Q)


_D = (-121665 * _inv(121666)) % _Q
_SQRTM1 = pow(2, (_Q - 1) // 4, _Q)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * _inv(_D * y * y + 1) % _Q
    x = pow(xx, (_Q + 3) // 8, _Q)
    if (x * x - xx) % _Q != 0:
        x = (x * _SQRTM1) % _Q
    if (x * x - xx) % _Q != 0:
        raise ValueError("not a square")
    return _Q - x if x % 2 else x


_BY = 4 * _inv(5) % _Q
BASE = [_xrecover(_BY) % _Q, _BY % _Q]


def _edwards(P, Qp):
    x1, y1 = P
    x2, y2 = Qp
    k = _D * x1 * x2 * y1 * y2 % _Q
    return [(x1 * y2 + x2 * y1) * _inv(1 + k) % _Q,
            (y1 * y2 + x1 * x2) * _inv(1 - k) % _Q]


def _scalarmult(P, e: int):
    if e == 0:
        return [0, 1]
    R = _scalarmult(P, e // 2)
    R = _edwards(R, R)
    return _edwards(R, P) if e & 1 else R


def _bit(h: bytes, i: int) -> int:
    return (h[i // 8] >> (i % 8)) & 1


def _encodepoint(P) -> bytes:
    x, y = P
    bits = [(y >> i) & 1 for i in range(255)] + [x & 1]
    return bytes(sum(bits[i * 8 + j] << j for j in range(8)) for i in range(32))


def _decodepoint(s: bytes):
    if len(s) != 32:
        raise ValueError("bad point")
    y = sum(2 ** i * _bit(s, i) for i in range(255))
    if y >= _Q:
        raise ValueError("y out of range")
    x = _xrecover(y)
    if x & 1 != _bit(s, 255):
        x = _Q - x
    if (-x * x + y * y - 1 - _D * x * x * y * y) % _Q != 0:
        raise ValueError("not on curve")
    return [x, y]


def _hint(m: bytes) -> int:
    h = _H(m)
    return sum(2 ** i * _bit(h, i) for i in range(2 * 256)) % _L


def _ed_verify(sig64: bytes, msg: bytes, pub32: bytes) -> bool:
    try:
        if len(sig64) != 64 or len(pub32) != 32:
            return False
        R = _decodepoint(sig64[:32])
        A = _decodepoint(pub32)
        S = int.from_bytes(sig64[32:], "little")
        if S >= _L:
            return False
        k = _hint(sig64[:32] + pub32 + msg)
        return _scalarmult(BASE, S) == _edwards(R, _scalarmult(A, k))
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════════
# 编解码 / 业务规则（与注册机同口径）
# ══════════════════════════════════════════════════════════════════
_B64_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _b64d(s: str) -> bytes:
    """严格 base64url 解码（固化规则 §3.1，与注册机 core 逐字一致）。

    拒绝非规范编码：base64 末字符低位 bit 被篡改时解码字节不变，
    若不校验「解码后重编码是否逐字相等」，会出现「改了却仍验过」。
    """
    if not s or not _B64_RE.match(s):
        raise ValueError("bad base64url alphabet")
    b = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    if _b64e(b) != s:
        raise ValueError("non-canonical base64url")
    return b


def _parse_iso(s: str) -> _dt.datetime:
    if not isinstance(s, str) or not s.endswith("Z"):
        raise ValueError("bad iso")
    return _dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=_dt.timezone.utc)


def _canonical(p: Dict[str, Any]) -> bytes:
    return json.dumps({k: p.get(k) for k in PAYLOAD_FIELDS},
                      ensure_ascii=False, separators=(",", ":"),
                      sort_keys=False).encode("utf-8")


def check(
    code: str,
    *,
    pid: str,
    machine_fp: str = "",
    revoked_sns: Optional[Set[str]] = None,
    now: Optional[_dt.datetime] = None,
    public_keys: Optional[Dict[str, bytes]] = None,
) -> Tuple[bool, str, str, Optional[Dict[str, Any]]]:
    """校验一枚注册码。返回 (ok, err_code, payload, 中文人话)。

    与注册机 core/yczh_license.py::verify() 返回顺序完全一致，避免双端认知偏差。
    产品端只需传自己的 `pid`；`machine_fp` 在绑定机器时传入本机指纹；
    `revoked_sns` 可选（服务端维护停用名单），不传则不做停用判断。
    """
    keys = public_keys or PUBLIC_KEYS
    if not isinstance(code, str):
        return False, "E_FORMAT", None, ERR["E_FORMAT"]
    s = re.sub(r"\s+", "", code.strip())
    parts = s.split(SEPARATOR)
    if len(parts) != 3 or parts[0] != PREFIX:
        return False, "E_FORMAT", None, ERR["E_FORMAT"]
    try:
        raw = _b64d(parts[1])
        _b64d(parts[2])                # sig 段同样严格（长度在验签里查）
        p = json.loads(raw.decode("utf-8"))
    except Exception:
        return False, "E_FORMAT", None, ERR["E_FORMAT"]
    if not isinstance(p, dict):
        return False, "E_PAYLOAD", None, ERR["E_PAYLOAD"]
    if p.get("v") != SPEC_VERSION:
        return False, "E_VERSION", None, ERR["E_VERSION"]
    if p.get("alg") != ALG:
        return False, "E_ALG", None, ERR["E_ALG"]
    if any(k not in p for k in PAYLOAD_FIELDS) or _canonical(p) != raw:
        return False, "E_PAYLOAD", None, ERR["E_PAYLOAD"]
    if p["pid"] != pid:
        return False, "E_PID", p, ERR["E_PID"]
    pk = keys.get(p["kid"])
    if pk is None:
        return False, "E_KID", p, ERR["E_KID"]
    try:
        if not _ed_verify(_b64d(parts[2]), parts[1].encode("ascii"), pk):
            return False, "E_SIGN", p, ERR["E_SIGN"]
    except Exception:
        return False, "E_FORMAT", p, ERR["E_FORMAT"]
    try:
        t = now or _dt.datetime.now(_dt.timezone.utc)
        if t < _parse_iso(p["nbf"]):
            return False, "E_NOT_YET", p, ERR["E_NOT_YET"]
        if t >= _parse_iso(p["exp"]):
            return False, "E_EXPIRED", p, ERR["E_EXPIRED"]
    except Exception:
        return False, "E_PAYLOAD", p, ERR["E_PAYLOAD"]
    if p["mid"] and p["mid"] != (machine_fp or ""):
        return False, "E_MID", p, ERR["E_MID"]
    if revoked_sns and p["sn"] in revoked_sns:
        return False, "E_REVOKED", p, ERR["E_REVOKED"]
    return True, "OK", p, ERR["OK"]


def key_fingerprint(pub: Optional[bytes] = None) -> str:
    import hashlib
    return hashlib.sha256(pub or PUBLIC_KEYS[DEFAULT_KID]).hexdigest()[:16].upper()


# ── 独立自检：python yczh_license_verify.py --selftest ─────────────
def _selftest() -> int:
    """产品端接上前先跑：RFC8032 向量 + 与固化公钥一致性 + 各类拒绝。"""
    sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    pk = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    sig = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555"
        "fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
    ok = _ed_verify(sig, b"", pk)
    print("RFC8032 VECTOR1 verify =", ok)
    print("固化公钥指纹 =", key_fingerprint())
    print("规格 =", SPEC_ID + "-V" + str(SPEC_VERSION), "支持 kid =", list(PUBLIC_KEYS))
    bad = check("YCZH1.abc.def", pid="yinian.koubo")
    print("乱码拒绝 =", bad[1] == "E_FORMAT")
    return 0 if ok and bad[1] == "E_FORMAT" else 1


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        raise SystemExit(_selftest())
    if len(sys.argv) > 1:
        o, e, p, m = check(sys.argv[1], pid=(sys.argv[2] if len(sys.argv) > 2 else "yinian.koubo"))
        print(("有效 " if o else "无效 ") + e + " — " + m)
        if p:
            print(json.dumps(p, ensure_ascii=False, indent=2))
    else:
        print(__doc__)
