"""Native folder picker for loopback UI (Windows FolderBrowserDialog)."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass


class FolderPickCancelled(Exception):
    """User dismissed the native folder dialog."""


class FolderPickUnsupported(Exception):
    """Platform cannot open a native folder dialog."""


@dataclass(frozen=True)
class FolderPickResult:
    root_path: str


_PS_SCRIPT = r"""
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = 'Select a project folder for AgentForge'
$dialog.ShowNewFolderButton = $true
$result = $dialog.ShowDialog()
if ($result -eq [System.Windows.Forms.DialogResult]::OK -and $dialog.SelectedPath) {
  [Console]::Out.Write($dialog.SelectedPath)
  exit 0
}
exit 2
"""


def pick_folder_windows(*, timeout_sec: float = 300.0) -> FolderPickResult:
    if os.name != "nt":
        raise FolderPickUnsupported("Native folder picker is only available on Windows")
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-STA",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                _PS_SCRIPT,
            ],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise FolderPickUnsupported(f"Failed to open folder dialog: {exc}") from exc
    if completed.returncode == 2:
        raise FolderPickCancelled()
    if completed.returncode != 0:
        detail = (
            completed.stderr or completed.stdout or ""
        ).strip() or f"exit {completed.returncode}"
        raise FolderPickUnsupported(f"Folder dialog failed: {detail}")
    path = (completed.stdout or "").strip()
    if not path:
        raise FolderPickCancelled()
    return FolderPickResult(root_path=path)


def pick_folder() -> FolderPickResult:
    if os.name == "nt":
        return pick_folder_windows()
    raise FolderPickUnsupported("Native folder picker is only available on Windows")
