"""Passive Windows host path helpers for product discovery (no process launch)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows
    winreg = None  # type: ignore[assignment]


def windows_native_envs(environment: str) -> bool:
    return environment in {"windows_native", "windows"}


def read_text_if_exists(path: Path, *, max_bytes: int = 256) -> str | None:
    try:
        if not path.is_file():
            return None
        raw = path.read_bytes()[:max_bytes]
        return raw.decode("utf-8", errors="replace").strip() or None
    except OSError:
        return None


def uninstall_display_entries(*, name_substr: str) -> list[dict[str, str]]:
    """Read HKCU/HKLM Uninstall keys matching DisplayName (passive registry read)."""
    if winreg is None or sys.platform != "win32":
        return []
    roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
    ]
    needle = name_substr.casefold()
    found: list[dict[str, str]] = []
    for hive, subkey in roots:
        try:
            with winreg.OpenKey(hive, subkey) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as item:
                            name, _ = _reg_str(item, "DisplayName")
                            if not name or needle not in name.casefold():
                                continue
                            version, _ = _reg_str(item, "DisplayVersion")
                            icon, _ = _reg_str(item, "DisplayIcon")
                            location, _ = _reg_str(item, "InstallLocation")
                            found.append(
                                {
                                    "displayName": name,
                                    "displayVersion": version or "unknown",
                                    "displayIcon": icon or "",
                                    "installLocation": location or "",
                                }
                            )
                    except OSError:
                        continue
        except OSError:
            continue
    return found


def _reg_str(key: object, name: str) -> tuple[str | None, int]:
    if winreg is None:
        return None, 0
    try:
        value, typ = winreg.QueryValueEx(key, name)  # type: ignore[arg-type]
        if typ in {winreg.REG_SZ, winreg.REG_EXPAND_SZ} and isinstance(value, str):
            return value.strip() or None, typ
    except OSError:
        pass
    return None, 0


def exe_from_display_icon(display_icon: str) -> Path | None:
    if not display_icon:
        return None
    # Uninstall DisplayIcon often looks like `C:\path\app.exe,0`
    raw = display_icon.split(",", 1)[0].strip().strip('"')
    path = Path(os.path.expandvars(raw))
    return path if path.suffix.casefold() == ".exe" else None


def first_existing(paths: list[Path]) -> Path | None:
    for path in paths:
        try:
            if path.is_file() or path.is_dir():
                return path
        except OSError:
            continue
    return None
