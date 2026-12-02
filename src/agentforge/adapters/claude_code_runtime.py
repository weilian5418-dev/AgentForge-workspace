"""Claude Code CLI runtime helpers (print/json drive surface)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ClaudeCodeRuntimeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def resolve_claude_cli(installation_ref: str | Path | None = None) -> Path | None:
    """Locate Claude Code CLI without launching a task."""
    env = os.environ.get("AGENTFORGE_CLAUDE_BIN")
    candidates: list[Path] = []
    if env:
        candidates.append(Path(env))
    if installation_ref is not None:
        path = Path(installation_ref)
        if path.is_file():
            candidates.append(path)
    which = shutil.which("claude")
    if which:
        candidates.append(Path(which))
    # npm shim on Windows often resolves to .cmd alongside .ps1
    npm = Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd"
    candidates.append(npm)
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def probe_version(claude_bin: Path, *, timeout_sec: float = 15.0) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            [str(claude_bin), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "detail": f"version_failed:{type(exc).__name__}"}
    text = ((completed.stdout or "") + (completed.stderr or "")).strip()
    ok = completed.returncode == 0 and ("Claude" in text or "claude" in text.casefold() or text)
    return {
        "ok": ok,
        "detail": "version_ok" if ok else f"version_exit_{completed.returncode}",
        "versionText": text.splitlines()[0][:80] if text else "",
        "returncode": completed.returncode,
    }


def probe_auth_status(claude_bin: Path, *, timeout_sec: float = 20.0) -> dict[str, Any]:
    """Presence-only auth probe via `claude auth status` — never returns secrets."""
    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return {
            "status": "authenticated",
            "detail": "ANTHROPIC_API_KEY present in process environment",
            "evidenceRefs": ["env:ANTHROPIC_API_KEY_present"],
        }
    try:
        completed = subprocess.run(
            [str(claude_bin), "auth", "status"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "unknown",
            "detail": f"auth_status_failed:{type(exc).__name__}",
            "evidenceRefs": ["claude_auth_status_failed"],
        }
    raw = (completed.stdout or "").strip()
    try:
        payload = json.loads(raw) if raw.startswith("{") else {}
    except json.JSONDecodeError:
        payload = {}
    if isinstance(payload, dict) and payload.get("loggedIn") is True:
        method = str(payload.get("authMethod") or "unknown")
        return {
            "status": "authenticated",
            "detail": f"claude auth status loggedIn via {method}",
            "evidenceRefs": ["claude_auth_status_logged_in", f"authMethod:{method}"],
        }
    if isinstance(payload, dict) and payload.get("loggedIn") is False:
        return {
            "status": "unauthenticated",
            "detail": "claude auth status loggedIn=false",
            "evidenceRefs": ["claude_auth_status_logged_out"],
        }
    return {
        "status": "unknown",
        "detail": f"claude auth status unrecognized (exit={completed.returncode})",
        "evidenceRefs": ["claude_auth_status_unrecognized"],
    }


@dataclass
class PrintRunResult:
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    session_id: str | None = None
    final_text: str = ""
    is_error: bool = False
    error_message: str | None = None
    raw_result: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)


def _parse_json_result(stdout: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    text = stdout.strip()
    if not text:
        return None, []
    # Prefer a single JSON object (output-format=json).
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return obj, [obj]
        except json.JSONDecodeError:
            pass
    # Fallback: NDJSON / stream-json — take last result-like object.
    events: list[dict[str, Any]] = []
    last_result: dict[str, Any] | None = None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        events.append(payload)
        if payload.get("type") == "result" or payload.get("session_id") or payload.get("result"):
            last_result = payload
    return last_result, events


def build_print_command(
    *,
    claude_bin: Path,
    prompt: str,
    session_id: str | None = None,
    permission_mode: str = "dontAsk",
    output_format: str = "json",
) -> list[str]:
    cmd = [
        str(claude_bin),
        "-p",
        "--output-format",
        output_format,
        "--permission-mode",
        permission_mode,
        "--permission-prompts",
        "none",
    ]
    if session_id:
        cmd.extend(["--resume", session_id])
    cmd.append(prompt)
    return cmd


def print_env() -> dict[str, str]:
    env = os.environ.copy()
    # Avoid interactive TTY assumptions; force UTF-8 so Windows GBK does not blow up JSON.
    env.setdefault("CI", "1")
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def parse_print_result(
    *,
    exit_code: int,
    stdout: str,
    stderr: str,
) -> PrintRunResult:
    raw, events = _parse_json_result(stdout)
    session = None
    final_text = ""
    is_error = exit_code != 0
    error_message = None
    if isinstance(raw, dict):
        session = raw.get("session_id") or raw.get("sessionId")
        if not isinstance(session, str) or not session:
            session = None
        result_field = raw.get("result")
        if isinstance(result_field, str):
            final_text = result_field
        elif isinstance(raw.get("text"), str):
            final_text = str(raw["text"])
        is_error = bool(raw.get("is_error")) or is_error
        if raw.get("subtype") == "error" or raw.get("type") == "error":
            is_error = True
        err = raw.get("error") or raw.get("message")
        if is_error and err:
            error_message = str(err)[:500]
    if not final_text and stdout.strip() and not stdout.strip().startswith("{"):
        final_text = stdout.strip()[:8000]
    if is_error and not error_message:
        error_message = (stderr or stdout or f"exit_{exit_code}")[:500]
    return PrintRunResult(
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        session_id=str(session) if session else None,
        final_text=final_text,
        is_error=is_error,
        error_message=error_message,
        raw_result=raw or {},
        events=events,
    )


def run_print(
    *,
    claude_bin: Path,
    cwd: Path,
    prompt: str,
    session_id: str | None = None,
    timeout_sec: float = 300.0,
    permission_mode: str = "dontAsk",
    output_format: str = "json",
) -> PrintRunResult:
    """Run `claude -p` non-interactively. Does not enable bypassPermissions."""
    if not cwd.is_dir():
        raise ClaudeCodeRuntimeError("cwd_invalid", f"workspace cwd missing: {cwd}")
    cmd = build_print_command(
        claude_bin=claude_bin,
        prompt=prompt,
        session_id=session_id,
        permission_mode=permission_mode,
        output_format=output_format,
    )
    env = print_env()
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
            cwd=str(cwd),
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ClaudeCodeRuntimeError(
            "timeout", f"claude -p timed out after {timeout_sec}s"
        ) from exc
    except OSError as exc:
        raise ClaudeCodeRuntimeError("spawn_failed", f"{type(exc).__name__}: {exc}") from exc

    return parse_print_result(
        exit_code=int(completed.returncode),
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )
