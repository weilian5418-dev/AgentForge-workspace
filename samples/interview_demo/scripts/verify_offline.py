#!/usr/bin/env python3
"""Offline acceptance for samples/interview_demo/workspace (no DB, no products)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "workspace"


def main() -> int:
    if not WORKSPACE.is_dir():
        print(f"missing workspace: {WORKSPACE}", file=sys.stderr)
        return 2
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        str(WORKSPACE / "tests"),
        "-q",
        "--tb=short",
    ]
    print("running:", " ".join(cmd))
    completed = subprocess.run(cmd, cwd=str(WORKSPACE), check=False)
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
