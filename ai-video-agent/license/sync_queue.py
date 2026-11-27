"""懒同步队列（预留，一期不实现、不发任何请求）。

4 个端点 POST /lic/activate、/lic/recharge、/usage/sync、/agent/settle
在「管理员激活码 + BYOK 直连」模式下全部不触发；启动与运行期均不联网。
仅未来启用平台额度时按 首次激活/充值/对账/代理结算 四个触发点访问。
"""
ENDPOINTS = {
    "activate": "/lic/activate",
    "recharge": "/lic/recharge",
    "usage_sync": "/usage/sync",
    "agent_settle": "/agent/settle",
}

def enqueue(kind: str, payload: dict):
    raise NotImplementedError("一期不发请求：懒同步队列预留未启用")
