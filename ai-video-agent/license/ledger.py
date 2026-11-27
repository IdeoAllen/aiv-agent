"""额度账本 · hash chain（预留，一期不启用、不写入、不发请求）。

依据规格 §13.7：BYOK 直连下 usage_units 恒为 0，无代付、无记账防篡改需求。
仅当未来切换到「平台额度」模式（备选 B 补轻量服务端）时启用。
"""
import hashlib, json

def row_hash(seq: int, job_id: str, units: float, prev_hash: str) -> str:
    raw = json.dumps({"seq": seq, "job_id": job_id,
                      "units": units, "prev": prev_hash},
                     sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()

def append(*args, **kwargs):
    raise NotImplementedError("一期 BYOK 直连，额度账本预留未启用")
