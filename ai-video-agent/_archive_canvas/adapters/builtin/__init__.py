"""内置非 AI 节点：素材输入 / 标题 / 分支 / 汇聚 / 离线示例回放。

与 adapters.local|cloud 解耦：这些节点不调用任何模型、不发网络请求，
统一 run(ctx) -> Artifacts 签名，由 scheduler.default_executor 按端口分发。
"""
