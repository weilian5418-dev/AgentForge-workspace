#!/usr/bin/env python3
"""Copy reference/ into workspace/ for offline pass-path demos only.

This is NOT a product transcript. Label evidence lane=offline_fixture.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "reference" / "items_api"
DST = ROOT / "workspace" / "src" / "items_api"


def main() -> int:
    if not REF.is_dir():
        print(f"missing reference: {REF}", file=sys.stderr)
        return 2
    DST.mkdir(parents=True, exist_ok=True)
    for name in ("app.py", "validation.py"):
        src = REF / name
        if not src.is_file():
            print(f"missing {src}", file=sys.stderr)
            return 2
        shutil.copy2(src, DST / name)
        print(f"copied {src.name} -> {DST / name}")
    print("lane=offline_fixture — revert workspace after demo if needed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
