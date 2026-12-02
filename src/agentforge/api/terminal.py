"""Local loopback terminal session API for run worktrees.

Default-off for interview/production honesty: arbitrary PowerShell is not a
sandbox. Prefer /api/v1/runner tickets with registered profiles. There is no
PTY or interactive streaming in this release — ``interactive`` is always false.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from starlette.exceptions import HTTPException

from agentforge.api.loopback_guard import assert_loopback
from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, ShortText, UtcDateTime
from agentforge.core.config import Settings
from agentforge.runtime.control import admits_new_work, read_admission
from agentforge.storage.models import Run
from agentforge.storage.uow import unit_of_work_connection

router = APIRouter(prefix="/api/v1", tags=["terminal"])

_FEATURE_DISABLED = (
    "feature_disabled: host terminal commands are disabled; "
    "use /api/v1/runner profiles and tickets for structured execution"
)


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _engine(request: Request, settings: Settings) -> Any:
    if settings.database_url is None or request.app.state.database is None:
        raise HTTPException(503, "Database is not configured")
    return request.app.state.database


def _require_terminal_enabled(settings: Settings) -> None:
    if not settings.host_terminal_commands_enabled:
        raise HTTPException(501, _FEATURE_DISABLED)


class TerminalSessionCreateRequest(ApiInputModel):
    shell: ShortText | None = "powershell"


class TerminalSessionResponse(ContractModel):
    session_id: OpaqueId
    run_id: OpaqueId
    status: ShortText
    cwd: ShortText
    expires_at: UtcDateTime
    interactive: bool
    note: ShortText


class TerminalCommandRequest(ApiInputModel):
    command: str = Field(min_length=1, max_length=4000)


class TerminalCommandResponse(ContractModel):
    session_id: OpaqueId
    exit_code: int
    stdout: str = Field(max_length=200_000)
    stderr: str = Field(max_length=200_000)


def _session_dir(settings: Settings) -> Path:
    path = settings.state_dir.resolve() / "terminal-sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _load_session(settings: Settings, session_id: str) -> dict[str, Any]:
    path = _session_dir(settings) / f"{session_id}.json"
    if not path.is_file():
        raise HTTPException(404, "terminal_session_not_found: Session not found")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(500, "terminal_session_corrupt: Session metadata unreadable") from exc
    if not isinstance(data, dict):
        raise HTTPException(500, "terminal_session_corrupt: Session metadata invalid")
    expires = data.get("expiresAt")
    if isinstance(expires, str):
        try:
            if datetime.fromisoformat(expires) < datetime.now(UTC):
                raise HTTPException(410, "terminal_session_expired: Session expired")
        except ValueError:
            pass
    return data


@router.post(
    "/runs/{run_id}/terminal-sessions", response_model=TerminalSessionResponse, status_code=201
)
def create_terminal_session(
    request: Request,
    run_id: str,
    body: TerminalSessionCreateRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> TerminalSessionResponse:
    _require_terminal_enabled(settings)
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "Admission does not accept new work")
    assert_loopback(request, bridge="terminal")
    engine = _engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        run = uow.session.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "run_not_found: Run not found")
        _ = run
        cwd = str(settings.state_dir.resolve() / "runs" / run_id / "terminal")
    session_id = f"term_{uuid.uuid4().hex[:16]}"
    expires_at = datetime.now(UTC) + timedelta(hours=1)
    Path(cwd).mkdir(parents=True, exist_ok=True)
    payload = {
        "sessionId": session_id,
        "runId": run_id,
        "cwd": cwd,
        "shell": body.shell or "powershell",
        "expiresAt": expires_at.isoformat(),
        # No PTY / WebSocket in this release — one-shot NonInteractive commands only.
        "interactive": False,
    }
    (_session_dir(settings) / f"{session_id}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return TerminalSessionResponse(
        session_id=session_id,
        run_id=run_id,
        status="ready",
        cwd=cwd,
        expires_at=expires_at,
        interactive=False,
        note=(
            "Loopback one-shot PowerShell only; not a sandbox. "
            "cwd is not OS isolation. No PTY/WebSocket streaming."
        ),
    )


@router.post("/terminal-sessions/{session_id}/commands", response_model=TerminalCommandResponse)
def run_terminal_command(
    request: Request,
    session_id: str,
    body: TerminalCommandRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> TerminalCommandResponse:
    _require_terminal_enabled(settings)
    assert_loopback(request, bridge="terminal")
    meta = _load_session(settings, session_id)
    cwd = Path(str(meta.get("cwd") or "."))
    import subprocess

    # Bound local diagnostics shell — host privileges; not a sandbox.
    # Output is captured then truncated; this path is opt-in only.
    completed = subprocess.run(  # noqa: S603
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", body.command],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return TerminalCommandResponse(
        session_id=session_id,
        exit_code=int(completed.returncode),
        stdout=(completed.stdout or "")[:200_000],
        stderr=(completed.stderr or "")[:200_000],
    )
