"""Portable environment helpers for ordinary-user install (D19-03)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any


def resolve_owned_state_dir(raw: str | Path) -> Path:
    """Expand user paths including CJK/spaces; never hardcode a username home."""
    return Path(raw).expanduser().resolve()


def path_supports_non_ascii(sample: Path | None = None) -> dict[str, Any]:
    target = sample or Path.cwd() / "测试 路径 probe"
    try:
        parent = target.parent
        parent.mkdir(parents=True, exist_ok=True)
        probe = parent / ("_af_probe_" + "中文 空格.txt")
        probe.write_text("ok", encoding="utf-8")
        text = probe.read_text(encoding="utf-8")
        probe.unlink(missing_ok=True)
        return {"ok": text == "ok", "path": str(probe)}
    except OSError as exc:
        return {"ok": False, "error": type(exc).__name__}


def detect_privilege_assumptions() -> dict[str, Any]:
    """Report whether the process looks like an elevated/admin install path."""
    is_admin_hint = False
    if sys.platform == "win32":
        # Do not call Win32 elevation APIs; only surface env hints.
        windir = os.environ.get("WINDIR", "")
        program_files = os.environ.get("ProgramFiles", "")
        cwd = str(Path.cwd())
        is_admin_hint = bool(windir and cwd.lower().startswith(str(Path(windir)).lower())) or bool(
            program_files and cwd.lower().startswith(program_files.lower())
        )
    else:
        is_admin_hint = hasattr(os, "geteuid") and os.geteuid() == 0  # type: ignore[attr-defined]
    return {
        "assumesAdmin": is_admin_hint,
        "note": "ordinary-user install must not require admin or global PATH edits",
        "pathSep": os.sep,
        "platform": sys.platform,
    }
