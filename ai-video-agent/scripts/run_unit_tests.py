"""按文件隔离跑单元测试。

背景（测试报告 D1）：`tests/unit` 下多数用例在导入期把 AIV_DATA_DIR 等环境变量
指向各自的临时目录，而 `app.config` 在进程内只读取一次，因此整包单进程运行时
先导入的文件会"锁死"数据目录与登录态，造成 22 个跨文件污染型失败。

该脚本对每个测试文件启动独立进程，得到真实结果；文件无用例（pytest 退出码 5）
单独标注，不算失败。用法：

    python scripts/run_unit_tests.py            # 全量
    python scripts/run_unit_tests.py tiers      # 只跑名字含 tiers 的文件
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests" / "unit"
PAT = re.compile(r"(\d+) (passed|failed|error)")


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else ""
    files = sorted(p for p in TESTS.glob("test_*.py") if keyword in p.name)
    total = passed = failed = 0
    empty, broken = [], []
    for f in files:
        r = subprocess.run([sys.executable, "-m", "pytest", str(f), "-q", "--tb=short",
                            "-p", "no:cacheprovider"],
                           cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="ignore")
        tail = (r.stdout or "").strip().splitlines()
        summary = tail[-1] if tail else ""
        counts = {k: int(n) for n, k in PAT.findall(summary)}
        if r.returncode == 5:
            empty.append(f.name)
            print(f"SKIP  {f.name}  （无用例）")
            continue
        p, fail = counts.get("passed", 0), counts.get("failed", 0) + counts.get("error", 0)
        total += p + fail
        passed += p
        failed += fail
        flag = "PASS" if r.returncode == 0 else "FAIL"
        print(f"{flag}  {f.name}  {p} passed" + (f", {fail} failed" if fail else ""))
        if r.returncode != 0:
            broken.append(f.name)
            print("\n".join(tail[-25:]))
    print(f"\n合计：{total} 个用例，通过 {passed}，失败 {failed}；"
          f"文件 {len(files)} 个，无用例 {len(empty)}，失败文件 {len(broken)}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
