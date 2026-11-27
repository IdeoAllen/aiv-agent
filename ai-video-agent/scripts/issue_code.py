"""管理员签发激活码 CLI（私域人工发码）。

用法：
  python scripts/issue_code.py --machine <机器码> --id LIC-001
  python scripts/issue_code.py --list
  python scripts/issue_code.py --revoke LIC-001 --machine <新机器码>   # 换机补发

签发后把打印的激活码通过微信发给用户；用户填进 LicenseGatePage 即可。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from license import issue, ledger_admin, machine_id


def main() -> int:
    ap = argparse.ArgumentParser(description="管理员激活码签发")
    ap.add_argument("--machine", help="用户机器码（32 位）")
    ap.add_argument("--id", help="授权编号，如 LIC-001")
    ap.add_argument("--tier", default="buyout", help="授权档位")
    ap.add_argument("--days", type=int, default=3650)
    ap.add_argument("--list", action="store_true", help="查看发码台账")
    ap.add_argument("--revoke", help="作废旧授权编号（换机补发）")
    ap.add_argument("--note", default="")
    args = ap.parse_args()

    if args.list:
        for r in ledger_admin.list_all():
            print(f"{r['issued_at']}  {r['license_id']:12s} {r['status']:8s} "
                  f"{r['machine_fp']}  {r['note']}")
        return 0

    if args.revoke:
        ok = ledger_admin.revoke(args.revoke, args.note or "换机补发/作废")
        print("作废成功" if ok else "未找到有效授权")
        if not args.machine:
            return 0 if ok else 1

    if not args.machine:
        print("ERROR: 需要 --machine（或 --list / --revoke）")
        print(f"本机机器码示例：{machine_id.machine_fingerprint()}")
        return 1
    if len(args.machine) != 32:
        print("ERROR: 机器码应为 32 位")
        return 1

    lid = args.id or f"LIC-{ledger_admin.list_all().__len__() + 1:03d}"
    code = issue.issue(machine_fp=args.machine, license_id=lid,
                       tier=args.tier, days=args.days)
    ledger_admin.record(machine_fp=args.machine, license_id=lid,
                        tier=args.tier, note=args.note,
                        replaced=args.revoke or "")
    print("\n" + "=" * 60)
    print(f"授权编号：{lid}    机器码：{args.machine}    档位：{args.tier}")
    print("请把下面这串激活码发给用户（微信/私域）：\n")
    print(code)
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
