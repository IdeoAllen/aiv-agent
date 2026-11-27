"""稳定机器码：WMI/CIM 主板 UUID + 磁盘序列号 + CPU ProcessorId。

依据 ADR-0001 §6.3：删除 platform.node()/getpass.getuser()/platform.processor()
与 `*` 万能码；三元组缺失项降级 + 稳定排序，避免换用户名/主机名导致机器码漂移。
全程离线，不联网、不采集隐私内容。
"""
from __future__ import annotations

import hashlib
import subprocess
from functools import lru_cache
from typing import Dict, List, Tuple

SALT = "yczh-admin-license-v1"
_PS = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$b=(Get-CimInstance Win32_BaseBoard).UUID;"
    "$d=@(Get-CimInstance Win32_DiskDrive | Select-Object -ExpandProperty SerialNumber) -join ',';"
    "$c=@(Get-CimInstance Win32_Processor | Select-Object -ExpandProperty ProcessorId) -join ',';"
    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
    "Write-Output \"$b`n$d`n$c\""
)


@lru_cache(maxsize=1)
def _cim_parts_cached() -> Tuple[str, str, str]:
    """进程内只跑一次 CIM 查询（约 3s）；后续调用瞬时返回。

    status / machine-id / 前端 boot 曾各触发一次 PowerShell，串行叠加导致
    冷启动首屏白屏可达十几秒。缓存后同一进程内最多一次。
    """
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS],
            capture_output=True, text=True, timeout=12, encoding="utf-8",
        ).stdout.strip()
        lines = [ln.strip() for ln in out.splitlines()]
        while len(lines) < 3:
            lines.append("")
        return (lines[0], lines[1], lines[2])
    except Exception:
        return ("", "", "")


def _cim_parts() -> Dict[str, str]:
    board, disk, cpu = _cim_parts_cached()
    return {"board": board, "disk": disk, "cpu": cpu}


def _fallback_parts() -> Dict[str, str]:
    """CIM 全空时（精简版 Windows / 虚拟机）的稳定降级：只取 CPU 与系统 UUID。"""
    import platform, uuid
    return {
        "board": str(uuid.getnode()),
        "disk": "",
        "cpu": platform.machine(),
    }


def machine_fingerprint() -> str:
    parts = _cim_parts()
    if not any(parts.values()):
        parts = _fallback_parts()
    # 稳定排序 + 缺失降级：缺失项用固定占位，不引入易变值
    values: List[str] = []
    for k in ("board", "disk", "cpu"):
        v = (parts.get(k) or "").strip()
        values.append(v if v else "NA")
    raw = "|".join([SALT] + values)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def machine_fp_detail() -> Dict[str, str]:
    parts = _cim_parts()
    used_fallback = not any(parts.values())
    if used_fallback:
        parts = _fallback_parts()
    return {"fp": machine_fingerprint(),
            "source": "fallback" if used_fallback else "cim",
            "parts_present": ",".join(k for k, v in parts.items() if v)}
