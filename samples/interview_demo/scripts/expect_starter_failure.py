#!/usr/bin/env python3
"""Assert the starter workspace fails acceptance (offline fixture)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "scripts" / "verify_offline.py"


def main() -> int:
    completed = subprocess.run(
        [sys.executable, str(VERIFY)],
        cwd=str(ROOT.parents[1]),
        check=False,
    )
    if completed.returncode == 0:
        print(
            "unexpected: starter (or current workspace) passed verify; "
            "restore incomplete workspace/src/items_api before demo",
            file=sys.stderr,
        )
        return 1
    print(f"ok: verify failed as expected (exit {completed.returncode})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
