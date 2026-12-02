"""Host terminal API defaults off; no subprocess when disabled."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import SecretStr

from agentforge.api.app import create_app
from agentforge.core.config import Settings

TOKEN = "a" * 32


def _client(**settings_kwargs: Any) -> TestClient:
    kwargs: dict[str, Any] = {
        "api_token": SecretStr(TOKEN),
        "database_url": "postgresql+psycopg://x/y",
        "state_dir": Path(".agentforge-test-terminal"),
    }
    kwargs.update(settings_kwargs)
    settings = Settings(**kwargs)
    app = create_app(settings)
    return TestClient(app, base_url="http://127.0.0.1")


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


def test_settings_default_disables_host_terminal() -> None:
    assert Settings().host_terminal_commands_enabled is False


def test_capabilities_declare_terminal_disabled(tmp_path: Path) -> None:
    with _client(state_dir=tmp_path) as client:
        res = client.get("/api/v1/capabilities", headers=_auth())
    assert res.status_code == 200
    body = res.json()
    assert body["hostTerminalCommands"] == "disabled"
    assert body["ptyInteractive"] is False
    assert body["structuredRunner"] is True


def test_create_session_disabled_returns_501_without_db(tmp_path: Path) -> None:
    with _client(state_dir=tmp_path, host_terminal_commands_enabled=False) as client:
        with patch("agentforge.api.terminal.unit_of_work_connection") as uow:
            res = client.post(
                "/api/v1/runs/run_x/terminal-sessions",
                headers=_auth(),
                json={"shell": "powershell"},
            )
    assert res.status_code == 501
    assert "feature_disabled" in res.text
    uow.assert_not_called()


def test_command_disabled_never_spawns_subprocess(tmp_path: Path) -> None:
    session_dir = tmp_path / "terminal-sessions"
    session_dir.mkdir(parents=True)
    session_id = "term_disabled_1"
    (session_dir / f"{session_id}.json").write_text(
        json.dumps(
            {
                "sessionId": session_id,
                "runId": "run_x",
                "cwd": str(tmp_path),
                "expiresAt": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                "interactive": False,
            }
        ),
        encoding="utf-8",
    )
    with _client(state_dir=tmp_path, host_terminal_commands_enabled=False) as client:
        with patch("subprocess.run") as run:
            res = client.post(
                f"/api/v1/terminal-sessions/{session_id}/commands",
                headers=_auth(),
                json={"command": "Write-Output hi"},
            )
    assert res.status_code == 501
    assert "feature_disabled" in res.text
    run.assert_not_called()


def test_command_expired_session_when_enabled(tmp_path: Path) -> None:
    session_dir = tmp_path / "terminal-sessions"
    session_dir.mkdir(parents=True)
    session_id = "term_expired_1"
    (session_dir / f"{session_id}.json").write_text(
        json.dumps(
            {
                "sessionId": session_id,
                "runId": "run_x",
                "cwd": str(tmp_path),
                "expiresAt": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
                "interactive": False,
            }
        ),
        encoding="utf-8",
    )
    with _client(state_dir=tmp_path, host_terminal_commands_enabled=True) as client:
        with patch("subprocess.run") as run:
            res = client.post(
                f"/api/v1/terminal-sessions/{session_id}/commands",
                headers=_auth(),
                json={"command": "Write-Output hi"},
            )
    assert res.status_code == 410
    assert "terminal_session_expired" in res.text
    run.assert_not_called()


def test_command_enabled_runs_subprocess_once(tmp_path: Path) -> None:
    session_dir = tmp_path / "terminal-sessions"
    session_dir.mkdir(parents=True)
    session_id = "term_ok_1"
    (session_dir / f"{session_id}.json").write_text(
        json.dumps(
            {
                "sessionId": session_id,
                "runId": "run_x",
                "cwd": str(tmp_path),
                "expiresAt": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                "interactive": False,
            }
        ),
        encoding="utf-8",
    )

    class _Completed:
        returncode = 0
        stdout = "ok\n"
        stderr = ""

    with _client(state_dir=tmp_path, host_terminal_commands_enabled=True) as client:
        with patch("subprocess.run", return_value=_Completed()) as run:
            res = client.post(
                f"/api/v1/terminal-sessions/{session_id}/commands",
                headers=_auth(),
                json={"command": "Write-Output ok"},
            )
    assert res.status_code == 200
    assert res.json()["exitCode"] == 0
    assert res.json()["stdout"].startswith("ok")
    run.assert_called_once()
    args = run.call_args
    assert args.args[0][:3] == ["powershell", "-NoProfile", "-NonInteractive"]


def test_capabilities_loopback_mode_when_enabled(tmp_path: Path) -> None:
    with _client(state_dir=tmp_path, host_terminal_commands_enabled=True) as client:
        res = client.get("/api/v1/capabilities", headers=_auth())
    assert res.status_code == 200
    assert res.json()["hostTerminalCommands"] == "loopback_noninteractive"
    assert res.json()["ptyInteractive"] is False
