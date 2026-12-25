#!/usr/bin/env python3
"""Runs every converter test file from the retcons-mod folder.

Usage:
    python3 tools/tests/run_all.py            # all test_*.py files
    python3 tools/tests/run_all.py preview    # only files whose name contains "preview"

Each test runs in its own Python process so one failure or sys.exit does not stop
the rest. The exit status is 0 only when every test file passes.
"""

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def main(argv=None):
    filters = [a.lower() for a in (sys.argv[1:] if argv is None else argv) if not a.startswith("-")]
    tests = sorted(
        name for name in os.listdir(HERE)
        if name.startswith("test_") and name.endswith(".py")
        and (not filters or any(f in name.lower() for f in filters))
    )
    if not tests:
        print("no test files match the filter")
        return 1
    failed = []
    started = time.time()
    for name in tests:
        print(f"=== {name} ===", flush=True)
        t0 = time.time()
        proc = subprocess.run([sys.executable, os.path.join("tools", "tests", name)], cwd=ROOT)
        dt = time.time() - t0
        if proc.returncode == 0:
            print(f"--- PASS {name} ({dt:.1f}s) ---", flush=True)
        else:
            print(f"--- FAIL {name} (exit {proc.returncode}, {dt:.1f}s) ---", flush=True)
            failed.append((name, proc.returncode))
    total = time.time() - started
    print()
    if failed:
        print(f"{len(failed)} of {len(tests)} test files failed in {total:.1f}s:")
        for name, code in failed:
            print(f"  {name}: exit {code}")
        return 1
    print(f"all {len(tests)} test files passed in {total:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
