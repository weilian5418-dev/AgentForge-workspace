"""DeepSeek Harness headless runtime helpers (isolated DSH_HOME only)."""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class DshRuntimeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def shared_dsh_home() -> Path:
    return Path.home() / ".dsh"


def assert_isolated_home(path: Path) -> Path:
    try:
        resolved = path.resolve()
        shared = shared_dsh_home().resolve()
    except OSError as exc:
        raise DshRuntimeError("dsh_home_invalid", f"cannot resolve dshHome: {exc}") from exc
    if resolved == shared:
        raise DshRuntimeError(
            "shared_dsh_home_refused",
            f"refusing shared DSH_HOME {shared}",
        )
    if not path.is_absolute():
        raise DshRuntimeError("dsh_home_invalid", "dshHome must be an absolute path")
    return resolved


def resolve_isolated_home(context: dict[str, Any]) -> Path:
    raw = context.get("dshHome") or context.get("dsh_home") or os.environ.get("AGENTFORGE_DSH_HOME")
    if raw:
        return assert_isolated_home(Path(str(raw)))
    workspace = context.get("workspaceRoot") or context.get("workspace_root")
    if not workspace:
        raise DshRuntimeError(
            "dsh_home_required",
            "absolute isolated dshHome or workspaceRoot required",
        )
    instance = (
        context.get("instanceId")
        or context.get("operationId")
        or context.get("profileId")
        or "default"
    )
    # Per-instance home under the bound workspace — never ~/.dsh.
    return assert_isolated_home(Path(str(workspace)) / ".agentforge" / "dsh_homes" / str(instance))


def bootstrap_headless_profile(*, dsh_bin: Path, dsh_home: Path, timeout_sec: float = 30.0) -> None:
    dsh_home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["DSH_HOME"] = str(dsh_home)
    try:
        completed = subprocess.run(
            [str(dsh_bin), "--profile", "headless", "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DshRuntimeError("bootstrap_failed", f"{type(exc).__name__}: {exc}") from exc
    text = (completed.stdout or "") + (completed.stderr or "")
    if "Usage: dsh --profile headless" not in text and "Answer one task" not in text:
        raise DshRuntimeError(
            "bootstrap_failed",
            f"headless help unrecognized (exit={completed.returncode})",
        )


@dataclass
class HeadlessRunResult:
    exit_code: int
    events: list[dict[str, Any]] = field(default_factory=list)
    stdout: str = ""
    stderr: str = ""
    session_id: str | None = None
    final_text: str = ""
    error_code: str | None = None
    error_message: str | None = None


def _parse_ndjson(stdout: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            events.append(payload)
    return events


def summarize_events(
    events: list[dict[str, Any]],
) -> tuple[str | None, str, str | None, str | None]:
    session_id = None
    final_text = ""
    error_code = None
    error_message = None
    for event in events:
        typ = event.get("type")
        if typ == "session" and event.get("sessionId"):
            session_id = str(event["sessionId"])
        if typ == "final" and isinstance(event.get("text"), str):
            final_text = event["text"]
        if typ == "status":
            reason = event.get("reason")
            if isinstance(reason, dict) and reason.get("kind") == "error":
                raw_err = reason.get("error")
                err = raw_err if isinstance(raw_err, dict) else {}
                error_code = str(err.get("code") or "ERROR")
                error_message = str(err.get("message") or "")
    return session_id, final_text, error_code, error_message


def build_headless_command(
    *,
    dsh_bin: Path,
    task: str,
    session_id: str | None = None,
) -> list[str]:
    args = [str(dsh_bin), "--profile", "headless", "--json"]
    if session_id:
        args.extend(["--session-id", session_id])
    args.append(task)
    return args


def headless_env(
    *,
    dsh_home: Path,
    env_extra: dict[str, str] | None = None,
) -> dict[str, str]:
    dsh_home = assert_isolated_home(dsh_home)
    env = os.environ.copy()
    env["DSH_HOME"] = str(dsh_home)
    if env_extra:
        env.update(env_extra)
    return env


def parse_headless_result(*, exit_code: int, stdout: str, stderr: str) -> HeadlessRunResult:
    events = _parse_ndjson(stdout)
    sid, final_text, error_code, error_message = summarize_events(events)
    return HeadlessRunResult(
        exit_code=int(exit_code),
        events=events,
        stdout=stdout,
        stderr=stderr,
        session_id=sid,
        final_text=final_text,
        error_code=error_code,
        error_message=error_message,
    )


def run_headless(
    *,
    dsh_bin: Path,
    dsh_home: Path,
    cwd: Path,
    task: str,
    session_id: str | None = None,
    timeout_sec: float = 120.0,
    env_extra: dict[str, str] | None = None,
) -> HeadlessRunResult:
    dsh_home = assert_isolated_home(dsh_home)
    if not cwd.is_dir():
        raise DshRuntimeError("cwd_invalid", "workspace cwd must be an existing directory")
    env = headless_env(dsh_home=dsh_home, env_extra=env_extra)
    args = build_headless_command(dsh_bin=dsh_bin, task=task, session_id=session_id)
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
            env=env,
            cwd=str(cwd),
        )
    except subprocess.TimeoutExpired as exc:
        raise DshRuntimeError("headless_timeout", f"headless exceeded {timeout_sec}s") from exc
    except OSError as exc:
        raise DshRuntimeError("headless_spawn_failed", str(exc)) from exc

    return parse_headless_result(
        exit_code=int(completed.returncode),
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )


def new_platform_session_token() -> str:
    return f"dshsess_{uuid.uuid4().hex}"
