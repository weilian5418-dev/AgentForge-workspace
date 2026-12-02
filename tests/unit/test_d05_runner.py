"""D05 Runner: profiles, path confinement, ticket replay/expiry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentforge.contracts.runner import RunnerExecuteRequest, RunnerTicketIssueRequest
from agentforge.runner.executor import perform_runner_dispatch
from agentforge.runner.paths import RunnerPathError, resolve_under_workspace, resolve_workspace_root
from agentforge.runner.profiles import execute_profile, list_profiles
from agentforge.runner.service import RunnerDispatch, RunnerError, RunnerService
from agentforge.runner.tickets import compute_runner_digest
from agentforge.storage.models import RunnerOperationRow


class _MemSession:
    def __init__(self) -> None:
        self.store: dict[tuple[type, str], Any] = {}
        self.added: list[Any] = []

    def add(self, row: Any) -> None:
        self.added.append(row)
        if getattr(row, "id", None):
            self.store[(type(row), row.id)] = row

    def flush(self) -> None:
        return None

    def get(self, model: type, key: str, **_kwargs: Any) -> Any | None:
        return self.store.get((model, key))

    def refresh(self, row: Any) -> None:
        return None

    def scalars(self, statement: Any) -> Any:
        from types import SimpleNamespace

        return SimpleNamespace(all=lambda: [])

    def execute(self, *_a: Any, **_k: Any) -> Any:
        assert "pg_advisory_xact_lock" in str(_a[0])
        return None


def _execute(service: RunnerService, request: RunnerExecuteRequest):
    claim = service.claim_execution(request)
    if isinstance(claim, RunnerDispatch):
        return service.finish_execution(claim, perform_runner_dispatch(claim))
    return claim


def _issue(
    svc: RunnerService,
    workspace: Path,
    *,
    profile_id: str = "prepare_dir",
    params: dict[str, Any] | None = None,
    expires_at: datetime | None = None,
) -> Any:
    body = RunnerTicketIssueRequest.model_validate(
        {
            "profileId": profile_id,
            "workspaceId": "ws_1",
            "workspaceRoot": str(workspace),
            "scope": "ws_1/",
            "params": params or {"path": "out"},
            "expiresAt": expires_at or (datetime.now(UTC) + timedelta(hours=1)),
        }
    )
    return svc.issue(body)


def test_profiles_include_blocked_container() -> None:
    ids = {p.profile_id for p in list_profiles()}
    assert "prepare_dir" in ids
    assert "run_in_container" in ids
    container = next(p for p in list_profiles() if p.profile_id == "run_in_container")
    assert container.docker_required is True
    assert container.host_supported is False


def test_path_escape_rejected(tmp_path: Path) -> None:
    root = resolve_workspace_root(str(tmp_path))
    with pytest.raises(RunnerPathError) as exc:
        resolve_under_workspace(root, "../outside.txt")
    assert exc.value.code == "invalid_relative_path"


def test_prepare_render_read_roundtrip(tmp_path: Path) -> None:
    session = _MemSession()
    svc = RunnerService(session)  # type: ignore[arg-type]
    ticket = _issue(svc, tmp_path, profile_id="prepare_dir", params={"path": "build"})
    done = _execute(
        svc,
        RunnerExecuteRequest.model_validate(
            {"operationId": ticket.operation_id, "actionDigest": ticket.action_digest}
        ),
    )
    assert done.status == "succeeded"
    assert (tmp_path / "build").is_dir()

    render = _issue(
        svc,
        tmp_path,
        profile_id="render",
        params={"path": "build/hello.txt", "content": "hi"},
    )
    rendered = _execute(
        svc,
        RunnerExecuteRequest.model_validate(
            {"operationId": render.operation_id, "actionDigest": render.action_digest}
        ),
    )
    assert rendered.status == "succeeded"
    assert (tmp_path / "build" / "hello.txt").read_text(encoding="utf-8") == "hi"

    read = _issue(
        svc,
        tmp_path,
        profile_id="read_snippet",
        params={"path": "build/hello.txt"},
    )
    got = _execute(
        svc,
        RunnerExecuteRequest.model_validate(
            {"operationId": read.operation_id, "actionDigest": read.action_digest}
        ),
    )
    assert got.status == "succeeded"
    assert got.result.get("content") == "hi"


def test_replay_returns_same_result(tmp_path: Path) -> None:
    session = _MemSession()
    svc = RunnerService(session)  # type: ignore[arg-type]
    ticket = _issue(svc, tmp_path, params={"path": "a"})
    req = RunnerExecuteRequest.model_validate(
        {"operationId": ticket.operation_id, "actionDigest": ticket.action_digest}
    )
    first = _execute(svc, req)
    second = _execute(svc, req)
    assert first.status == second.status == "succeeded"
    assert first.result == second.result


def test_digest_mismatch_rejected(tmp_path: Path) -> None:
    session = _MemSession()
    svc = RunnerService(session)  # type: ignore[arg-type]
    ticket = _issue(svc, tmp_path)
    with pytest.raises(RunnerError) as exc:
        _execute(
            svc,
            RunnerExecuteRequest.model_validate(
                {"operationId": ticket.operation_id, "actionDigest": "0" * 64}
            ),
        )
    assert exc.value.code == "action_digest_mismatch"


def test_expired_ticket(tmp_path: Path) -> None:
    session = _MemSession()
    svc = RunnerService(session)  # type: ignore[arg-type]
    ticket = _issue(
        svc,
        tmp_path,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    row = session.get(RunnerOperationRow, ticket.operation_id)
    assert row is not None
    row.expires_at = datetime(2020, 1, 1, tzinfo=UTC)
    with pytest.raises(RunnerError) as exc:
        _execute(
            svc,
            RunnerExecuteRequest.model_validate(
                {
                    "operationId": ticket.operation_id,
                    "actionDigest": ticket.action_digest,
                }
            ),
        )
    assert exc.value.code == "expired"


def test_frozen_workspace_cannot_issue_write_profile(tmp_path: Path) -> None:
    from agentforge.storage.models import GitWorkspaceRow

    session = _MemSession()
    now = datetime.now(UTC)
    session.add(
        GitWorkspaceRow(
            id="ws_1",
            project_id="proj_1",
            baseline_id="base_1",
            strategy="worktree",
            status="frozen",
            worktree_path=str(tmp_path.resolve()),
            source_root=str(tmp_path.resolve()),
            created_at=now,
            updated_at=now,
        )
    )
    svc = RunnerService(session)  # type: ignore[arg-type]
    with pytest.raises(RunnerError) as exc:
        _issue(svc, tmp_path, profile_id="prepare_dir", params={"path": "out"})
    assert exc.value.code == "workspace_frozen"


def test_workspace_root_mismatch_rejected(tmp_path: Path) -> None:
    from agentforge.storage.models import GitWorkspaceRow

    session = _MemSession()
    now = datetime.now(UTC)
    other = tmp_path / "other"
    other.mkdir()
    session.add(
        GitWorkspaceRow(
            id="ws_1",
            project_id="proj_1",
            baseline_id="base_1",
            strategy="worktree",
            status="active",
            worktree_path=str(other.resolve()),
            source_root=str(other.resolve()),
            created_at=now,
            updated_at=now,
        )
    )
    svc = RunnerService(session)  # type: ignore[arg-type]
    with pytest.raises(RunnerError) as exc:
        _issue(svc, tmp_path, profile_id="prepare_dir", params={"path": "out"})
    assert exc.value.code == "workspace_mismatch"


def test_container_profile_blocked(tmp_path: Path) -> None:
    session = _MemSession()
    svc = RunnerService(session)  # type: ignore[arg-type]
    ticket = _issue(svc, tmp_path, profile_id="run_in_container", params={})
    done = _execute(
        svc,
        RunnerExecuteRequest.model_validate(
            {"operationId": ticket.operation_id, "actionDigest": ticket.action_digest}
        ),
    )
    assert done.status == "blocked"


def test_running_reentry_needs_reconciliation(tmp_path: Path) -> None:
    session = _MemSession()
    svc = RunnerService(session)  # type: ignore[arg-type]
    ticket = _issue(svc, tmp_path)
    row = session.get(RunnerOperationRow, ticket.operation_id)
    assert row is not None
    row.status = "running"
    with pytest.raises(RunnerError) as exc:
        _execute(
            svc,
            RunnerExecuteRequest.model_validate(
                {
                    "operationId": ticket.operation_id,
                    "actionDigest": ticket.action_digest,
                }
            ),
        )
    assert exc.value.code == "needs_reconciliation"


def test_digest_changes_with_params() -> None:
    a = compute_runner_digest(
        profile_id="render",
        workspace_id="ws",
        node_id="local",
        attempt_id=None,
        generation=1,
        scope="s",
        params={"path": "a", "content": "1"},
    )
    b = compute_runner_digest(
        profile_id="render",
        workspace_id="ws",
        node_id="local",
        attempt_id=None,
        generation=1,
        scope="s",
        params={"path": "a", "content": "2"},
    )
    assert a != b


def test_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("nope", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    link = ws / "leak"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink not permitted on this host")
    root = resolve_workspace_root(str(ws))
    with pytest.raises(RunnerPathError) as exc:
        resolve_under_workspace(root, "leak/secret.txt")
    assert exc.value.code in {"symlink_escape", "path_escape"}


def test_approval_must_match_final_action_descriptor(tmp_path: Path) -> None:
    """Approve read A; issue write B with same attempt → rejected at issue."""
    from agentforge.permissions.action import ActionDescriptor, action_descriptor_digest
    from agentforge.storage.models import ApprovalMappingRow

    session = _MemSession()
    now = datetime.now(UTC)
    approved = ActionDescriptor(
        operation_type="runner:read_snippet",
        params={"path": "a.txt", "mode": "read"},
        workspace_id="ws_1",
        workspace_root=str(tmp_path.resolve()),
        scope="ws_1/",
        attempt_id="att_1",
        generation=1,
    )
    digest = action_descriptor_digest(approved)
    session.add(
        ApprovalMappingRow(
            id="appr_bind",
            run_id=None,
            instance_id=None,
            role_id=None,
            stage_id=None,
            attempt_id="att_1",
            action_digest=digest,
            action="read",
            native_request_id="n1",
            status="confirmed",
            user_decision="approve",
            native_confirmed=True,
            mapping_json={"semantic": "once", "sessionRef": "s1"},
            expires_at=now + timedelta(hours=1),
            created_at=now,
            updated_at=now,
        )
    )
    svc = RunnerService(session)  # type: ignore[arg-type]
    with pytest.raises(RunnerError) as exc:
        svc.issue(
            RunnerTicketIssueRequest.model_validate(
                {
                    "profileId": "render",
                    "workspaceId": "ws_1",
                    "workspaceRoot": str(tmp_path),
                    "scope": "ws_1/",
                    "attemptId": "att_1",
                    "params": {"path": "b.txt", "content": "write"},
                    "expiresAt": now + timedelta(hours=1),
                    "approvalId": "appr_bind",
                    "requireEffectiveApproval": True,
                }
            )
        )
    assert exc.value.code == "approval_action_mismatch"


def test_execute_profile_check_allowlist(tmp_path: Path) -> None:
    (tmp_path / "f.txt").write_text("x", encoding="utf-8")
    ok = execute_profile(
        "run_approved_check",
        workspace_root=tmp_path,
        params={"check": "path_exists", "path": "f.txt"},
    )
    assert ok["status"] == "succeeded"
    blocked = execute_profile(
        "run_approved_check",
        workspace_root=tmp_path,
        params={"check": "shell", "cmd": "echo hi"},
    )
    assert blocked["status"] == "blocked"


def test_available_container_reaches_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "agentforge.runner.service.container_runtime_available", lambda: (True, "ok")
    )
    svc = RunnerService(_MemSession())  # type: ignore[arg-type]
    ticket = _issue(
        svc,
        tmp_path,
        profile_id="run_in_container",
        params={"image": "example/check@sha256:" + "a" * 64, "command": ["check"]},
    )
    claim = svc.claim_execution(
        RunnerExecuteRequest.model_validate(
            {"operationId": ticket.operation_id, "actionDigest": ticket.action_digest}
        )
    )
    assert isinstance(claim, RunnerDispatch)
    done = svc.finish_execution(claim, {"status": "succeeded", "exitCode": 0})
    assert done.process_ref == f"docker:{ticket.operation_id}"
    assert done.result["executionReceipt"]["runnerSynchronousOnly"] is False
    with pytest.raises(RunnerError, match="synchronous"):
        svc.record_stop_evidence(ticket.operation_id)


def test_container_invalid_input_blocked_before_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def must_not_probe():
        raise AssertionError("invalid params must not probe daemon")

    monkeypatch.setattr("agentforge.runner.service.container_runtime_available", must_not_probe)
    svc = RunnerService(_MemSession())  # type: ignore[arg-type]
    ticket = _issue(
        svc,
        tmp_path,
        profile_id="run_in_container",
        params={"image": "example:latest", "command": ["check"]},
    )
    claim = svc.claim_execution(
        RunnerExecuteRequest.model_validate(
            {"operationId": ticket.operation_id, "actionDigest": ticket.action_digest}
        )
    )
    assert not isinstance(claim, RunnerDispatch)
    assert claim.status == "blocked"
    assert claim.result["errorCode"] == "image_digest_required"
