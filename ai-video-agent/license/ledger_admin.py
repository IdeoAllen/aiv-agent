"""发码台账（管理员侧，本地 JSON，不发请求）。

记录签发/作废，支撑「换机补发 / 单次作废重签」SOP。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from app import config

LEDGER = config.DATA_DIR / "admin" / "ledger.json"


def _read() -> List[dict]:
    if not LEDGER.exists():
        return []
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8"))
    except Exception:
        return []


def _write(rows: List[dict]) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(rows, ensure_ascii=False, indent=2),
                      encoding="utf-8")


def record(*, machine_fp: str, license_id: str, tier: str,
           note: str = "", replaced: str = "") -> dict:
    row = {
        "id": uuid.uuid4().hex[:12],
        "license_id": license_id,
        "machine_fp": machine_fp,
        "tier": tier,
        "status": "active",
        "replaced": replaced,
        "note": note,
        "issued_at": datetime.now().isoformat(timespec="seconds"),
    }
    rows = _read()
    rows.append(row)
    _write(rows)
    return row


def revoke(license_id: str, note: str = "换机补发/作废") -> bool:
    rows = _read()
    hit = False
    for r in rows:
        if r["license_id"] == license_id and r["status"] == "active":
            r["status"] = "revoked"
            r["note"] = note
            hit = True
    if hit:
        _write(rows)
    return hit


def list_all() -> List[dict]:
    return _read()


def find_by_machine(machine_fp: str) -> List[dict]:
    return [r for r in _read() if r["machine_fp"] == machine_fp]
