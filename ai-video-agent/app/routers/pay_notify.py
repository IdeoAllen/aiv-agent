"""微信支付回调：验签 → 解密 → 业务校验 → 幂等到账。

该路由不挂登录守卫（微信服务器直接调用），安全性完全依赖签名校验与
金额/商户号一致性检查；任何一项不通过都返回失败，绝不改订单状态。
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .. import db
from ..services import sale_tiers, wechat_pay

router = APIRouter(prefix="/api/pay", tags=["pay"])

SUCCESS = {"code": "SUCCESS", "message": "成功"}


def _fail(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": "FAIL", "message": message})


@router.post("/wechat/notify")
async def wechat_notify(request: Request):
    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    try:
        tx = wechat_pay.parse_notify(headers, body)
    except wechat_pay.WeChatPayError as exc:
        return _fail(401, str(exc))
    except Exception:  # noqa: BLE001 - 解密/解析异常一律拒绝
        return _fail(400, "回调报文无法解析")

    if tx.get("trade_state") != "SUCCESS":
        return SUCCESS  # 非成功交易只确认收到，不改变订单

    cfg = wechat_pay._cfg()  # noqa: SLF001 - 同模块协作，配置已通过 available() 校验
    if tx.get("mchid") != cfg["mchid"] or tx.get("appid") != cfg["appid"]:
        return _fail(400, "商户号或 AppID 不匹配")

    order_id = str(tx.get("out_trade_no") or "")
    conn = db.init()
    order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if order is None:
        return _fail(404, "订单不存在")
    total = int((tx.get("amount") or {}).get("total", -1))
    if total != int(order["total_amount_cents"]):
        return _fail(400, "支付金额与订单不一致")

    trade_no = str(tx.get("transaction_id") or "")
    event_id = f"wx:{trade_no or tx.get('_event_id') or order_id}"
    try:
        sale_tiers.fulfill_paid_order(conn, order_id, event_id, trade_no)
    except Exception as exc:  # noqa: BLE001 - 到账失败让微信重试
        return _fail(500, f"到账失败：{exc}")
    return SUCCESS
