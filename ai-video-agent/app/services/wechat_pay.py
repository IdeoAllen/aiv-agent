"""微信支付 API v3（Native 扫码）客户端。

只做四件事：下单拿 code_url、查单、回调验签、回调资源解密。
所有金额单位为「分」，与 orders.total_amount_cents 一致。

环境变量（缺任意一项即视为未配置，支付入口 fail-closed）：
  AIV_WECHAT_APPID              公众号/小程序 AppID
  AIV_WECHAT_MCHID              商户号
  AIV_WECHAT_SERIAL_NO          商户 API 证书序列号
  AIV_WECHAT_PRIVATE_KEY_PATH   商户私钥 apiclient_key.pem
  AIV_WECHAT_API_V3_KEY         APIv3 密钥（32 字节）
  AIV_WECHAT_NOTIFY_URL         回调地址（必须公网 https）
可选：
  AIV_WECHAT_PLATFORM_CERT_PATH 微信支付平台证书（不填则自动下载并缓存）
  AIV_WECHAT_API_BASE           默认 https://api.mch.weixin.qq.com
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.x509 import load_pem_x509_certificate
from fastapi import HTTPException

from .. import config

API_BASE = os.environ.get("AIV_WECHAT_API_BASE", "https://api.mch.weixin.qq.com").rstrip("/")
CERT_CACHE_DIR = Path(config.DATA_DIR) / "wechat_certs"
_cert_cache: dict[str, Any] = {}


class WeChatPayError(RuntimeError):
    pass


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _cfg() -> dict:
    cfg = {
        "appid": _env("AIV_WECHAT_APPID"),
        "mchid": _env("AIV_WECHAT_MCHID"),
        "serial_no": _env("AIV_WECHAT_SERIAL_NO"),
        "private_key_path": _env("AIV_WECHAT_PRIVATE_KEY_PATH"),
        "api_v3_key": _env("AIV_WECHAT_API_V3_KEY"),
        "notify_url": _env("AIV_WECHAT_NOTIFY_URL"),
    }
    missing = [k for k, v in cfg.items() if not v]
    if missing:
        raise WeChatPayError("微信支付缺少配置：" + "、".join(missing))
    if len(cfg["api_v3_key"].encode()) != 32:
        raise WeChatPayError("AIV_WECHAT_API_V3_KEY 必须是 32 字节")
    if not Path(cfg["private_key_path"]).is_file():
        raise WeChatPayError("商户私钥文件不存在：" + cfg["private_key_path"])
    if not cfg["notify_url"].startswith("https://"):
        raise WeChatPayError("AIV_WECHAT_NOTIFY_URL 必须是公网 https 地址")
    return cfg


def available() -> tuple[bool, str]:
    try:
        _cfg()
        return True, ""
    except WeChatPayError as exc:
        return False, str(exc)


def _private_key():
    return serialization.load_pem_private_key(
        Path(_env("AIV_WECHAT_PRIVATE_KEY_PATH")).read_bytes(), password=None)


def _sign(method: str, url_path: str, body: bytes) -> str:
    cfg = _cfg()
    nonce = secrets.token_hex(16)
    ts = str(int(time.time()))
    message = f"{method}\n{url_path}\n{ts}\n{nonce}\n{body.decode('utf-8')}\n".encode()
    signature = _private_key().sign(message, padding.PKCS1v15(), hashes.SHA256())
    return (f'WECHATPAY2-SHA256-RSA2048 mchid="{cfg["mchid"]}",'
            f'nonce_str="{nonce}",signature="{base64.b64encode(signature).decode()}",'
            f'timestamp="{ts}",serial_no="{cfg["serial_no"]}"')


def _http(method: str, url_path: str, payload: Optional[dict] = None) -> dict:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode() \
        if payload is not None else b""
    req = urllib.request.Request(
        API_BASE + url_path, data=body if body else None, method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "Authorization": _sign(method, url_path, body),
                 "User-Agent": "aiv-wechatpay/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15, context=ssl.create_default_context()) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise WeChatPayError(f"微信支付接口 {exc.code}：{detail}") from exc
    except urllib.error.URLError as exc:
        raise WeChatPayError(f"微信支付网络错误：{exc.reason}") from exc


def create_native(order: dict, description: str) -> dict:
    """Native 下单，返回 {code_url, order_id}。"""
    cfg = _cfg()
    payload = {
        "appid": cfg["appid"],
        "mchid": cfg["mchid"],
        "description": description[:127],
        "out_trade_no": order["id"],
        "notify_url": cfg["notify_url"],
        "amount": {"total": int(order["total_amount_cents"]), "currency": "CNY"},
    }
    data = _http("POST", "/v3/pay/transactions/native", payload)
    code_url = data.get("code_url", "")
    if not code_url:
        raise WeChatPayError("下单成功但未返回 code_url")
    return {"code_url": code_url, "order_id": order["id"],
            "amount_cents": int(order["total_amount_cents"])}


def query(out_trade_no: str) -> dict:
    """按商户订单号查单；返回微信原始交易对象。"""
    cfg = _cfg()
    return _http("GET", f"/v3/pay/transactions/out-trade-no/{out_trade_no}?mchid={cfg['mchid']}")


def _platform_cert(serial: str):
    """取平台证书：优先本地文件，其次下载缓存。"""
    if serial in _cert_cache:
        return _cert_cache[serial]
    configured = _env("AIV_WECHAT_PLATFORM_CERT_PATH")
    if configured and Path(configured).is_file():
        cert = load_pem_x509_certificate(Path(configured).read_bytes())
        if cert.serial_number and format(cert.serial_number, "X") == serial.upper():
            _cert_cache[serial] = cert
            return cert
    CERT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = CERT_CACHE_DIR / f"{serial}.pem"
    if cached.is_file():
        cert = load_pem_x509_certificate(cached.read_bytes())
        _cert_cache[serial] = cert
        return cert
    for item in _download_certs():
        if item["serial"] == serial:
            cert = load_pem_x509_certificate(item["pem"])
            cached.write_bytes(item["pem"])
            _cert_cache[serial] = cert
            return cert
    raise WeChatPayError(f"未找到微信支付平台证书：serial={serial}")


def _download_certs() -> list[dict]:
    cfg = _cfg()
    data = _http("GET", "/v3/certificates")
    out = []
    for item in data.get("data") or []:
        enc = item.get("encrypt_certificate") or {}
        pem = AESGCM(cfg["api_v3_key"].encode()).decrypt(
            enc["nonce"].encode(), base64.b64decode(enc["ciphertext"]),
            (enc.get("associated_data") or "").encode())
        out.append({"serial": item.get("serial_no", ""), "pem": pem})
    return out


def parse_notify(headers: dict, body: bytes) -> dict:
    """校验回调签名并解密 resource，返回交易对象（未做业务校验）。"""
    timestamp = headers.get("wechatpay-timestamp", "")
    nonce = headers.get("wechatpay-nonce", "")
    signature = headers.get("wechatpay-signature", "")
    serial = headers.get("wechatpay-serial", "")
    if not all((timestamp, nonce, signature, serial)):
        raise WeChatPayError("回调缺少微信支付签名头")
    if abs(int(time.time()) - int(timestamp)) > 300:
        raise WeChatPayError("回调时间戳超出 5 分钟")
    cert = _platform_cert(serial)
    message = f"{timestamp}\n{nonce}\n{body.decode('utf-8')}\n".encode()
    try:
        cert.public_key().verify(base64.b64decode(signature), message,
                                 padding.PKCS1v15(), hashes.SHA256())
    except Exception as exc:  # noqa: BLE001 - 验签失败一律拒绝
        raise WeChatPayError("回调签名校验失败") from exc
    envelope = json.loads(body)
    res = envelope.get("resource") or {}
    plain = AESGCM(_env("AIV_WECHAT_API_V3_KEY").encode()).decrypt(
        res["nonce"].encode(), base64.b64decode(res["ciphertext"]),
        (res.get("associated_data") or "").encode())
    tx = json.loads(plain)
    tx["_event_id"] = envelope.get("id", "")
    tx["_event_type"] = envelope.get("event_type", "")
    return tx


def to_http_error(exc: Exception) -> HTTPException:
    return HTTPException(502, f"微信支付失败：{exc}")
