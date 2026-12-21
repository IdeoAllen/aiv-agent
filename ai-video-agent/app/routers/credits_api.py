"""按条售卖：用户额度查询 + 兑换码核销 HTTP 接口（ADR-0124 扩展）。

挂载于 main.py 时加 ``dependencies=_GUARD`` → 必须登录（require_user 绑定 uid）。
单机零配置态 require_user 放行并绑定 LOCAL_UID；服务器多用户态无 token 401。
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from .. import credits, db, identity

router = APIRouter(prefix="/api/credits", tags=["credits"])


class RedeemIn(BaseModel):
    code: str


@router.get("")
def get_credits():
    """当前用户剩余条数。"""
    conn = db.init()
    return {"balance": credits.get_balance(conn, identity.uid())}


@router.post("/redeem")
def redeem(body: RedeemIn):
    """核销兑换码：成功返回新余额；无效/已用抛 400 且余额不变。"""
    conn = db.init()
    r = credits.redeem(conn, identity.uid(), body.code)
    return {"ok": True, "balance": r["balance"], "value": r["value"]}
