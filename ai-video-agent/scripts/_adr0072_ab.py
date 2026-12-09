# -*- coding: utf-8 -*-
"""A/B: is the single unittest FAIL caused by ADR-0072, or pre-existing baseline?

Runs test_no_llm_at_all_fails_loudly twice:
  A = patched (current) source
  B = pristine backup (pre-change) source
Restores A in a finally block and verifies md5 equality afterwards.
"""
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "ai-video-agent"
BK = ROOT / "工程底座" / "双版本模型配置备份_20261201_081408" / "ai-video-agent"
TMP = ROOT / "工程底座" / "验证证据_ADR0072" / "_ab_tmp"
TMP.mkdir(parents=True, exist_ok=True)
PY = str(ROOT / "工程底座" / "发行包" / "爆款口播智能体" / "runtime" / "python.exe")

FILES = ["adapters/local/engines.py", "app/config.py",
         "app/routers/models.py", "adapters/contracts/capability.json"]
TEST = "tests.unit.test_llm_config.TestPrompt1.test_no_llm_at_all_fails_loudly"


def md5(p):
    return hashlib.md5(Path(p).read_bytes()).hexdigest()


def run_test():
    r = subprocess.run([PY, "-m", "unittest", TEST, "-v"],
                       cwd=str(SRC), capture_output=True, text=True, timeout=90)
    out = (r.stdout or "") + (r.stderr or "")
    return r.returncode, out


def main():
    before = {f: md5(SRC / f) for f in FILES}
    rcA, outA = run_test()
    print("=== A (patched current) rc=%d ===" % rcA)
    print(outA.strip().splitlines()[-1] if outA.strip() else "(no output)")

    # swap in pristine backup
    for f in FILES:
        shutil.copy2(SRC / f, TMP / Path(f).name)
        shutil.copy2(BK / f, SRC / f)
    try:
        rcB, outB = run_test()
        print("=== B (pristine backup) rc=%d ===" % rcB)
        print(outB.strip().splitlines()[-1] if outB.strip() else "(no output)")
    finally:
        for f in FILES:
            shutil.copy2(TMP / Path(f).name, SRC / f)

    after = {f: md5(SRC / f) for f in FILES}
    restored = before == after
    print("=== restored to patched current: %s ===" % restored)
    verdict = ("PRE-EXISTING (not caused by ADR-0072)" if rcA == rcB
               else "REGRESSION caused by ADR-0072")
    print("=== verdict: rcA=%d rcB=%d -> %s ===" % (rcA, rcB, verdict))
    (ROOT / "工程底座" / "验证证据_ADR0072" / "ab_result.txt").write_text(
        "A_rc=%d\nB_rc=%d\nrestored=%s\nverdict=%s\n\n--- A ---\n%s\n\n--- B ---\n%s\n"
        % (rcA, rcB, restored, verdict, outA, outB), encoding="utf-8")
    return 0 if restored and rcA == rcB else 1


sys.exit(main())
