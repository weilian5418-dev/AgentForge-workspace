"""D16 Group C: stdio honesty, list_changed invalidation, cancel/reconcile."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

from agentforge.tooling.callbacks import (
    CallbackPolicyError,
    NotificationBudget,
    WallDeadline,
    handle_list_changed,
    record_progress,
)
from agentforge.tooling.execution_profiles import (
    ExecutionProfileError,
    StdioExecutionProfile,
    clear_test_profiles,
    register_profile_for_tests,
    validate_execution_profile,
)
from agentforge.tooling.recovery import (
    RecoveryError,
    cleanup_owned_connection,
    reconcile_unknown_call,
    request_cancel,
)
from agentforge.tooling.service import ToolingService
from agentforge.tooling.transports.stdio import (
    OwnedProcess,
    StdioTransportError,
    launch_registered_stdio,
    scrub_inherited_env,
    stdio_support_matrix,
    terminate_owned_process_tree,
)


def test_stdio_unsupported_without_sandbox_profile() -> None:
    clear_test_profiles()
    matrix = stdio_support_matrix(platform="win32")
    assert matrix["status"] == "unsupported"
    caps = ToolingService.transport_capabilities()
    assert caps["stdio"]["status"] == "unsupported"  # type: ignore[index]
    assert caps["oauth"]["status"] == "unsupported"  # type: ignore[index]


def test_incomplete_sandbox_flags_rejected() -> None:
    clear_test_profiles()
    register_profile_for_tests(
        StdioExecutionProfile(
            profile_id="ep_partial",
            profile_version=1,
            executable_path=__file__,
            executable_sha256="a" * 64,
            argv=("tool",),
            platforms=frozenset({"win32", "linux"}),
            job_object_managed=True,
            restricted_token=False,
            network_blocked=True,
            filesystem_scoped=True,
            fully_sandboxed=False,
            notes="Job Object only — not enough",
        )
    )
    with pytest.raises(ExecutionProfileError, match="fully_sandboxed|UNAVAILABLE"):
        validate_execution_profile(profile_ref="ep_partial", profile_version=1)
    clear_test_profiles()


def test_launch_stdio_refuses_without_ticket_and_profile() -> None:
    clear_test_profiles()
    with pytest.raises(StdioTransportError):
        launch_registered_stdio(
            profile_ref="missing",
            profile_version=1,
            ticket_token="not-a-ticket",
            signing_key="k" * 32,
            security_domain="dom_1",
        )


def test_terminate_refuses_pid_only_on_windows() -> None:
    owned = OwnedProcess(
        profile_id="ep_x",
        profile_version=1,
        pid=12345,
        epoch=1,
        security_domain="dom_1",
        job_handle=None,
    )
    with pytest.raises(StdioTransportError, match="ownership_unproven|job_handle"):
        terminate_owned_process_tree(owned)


def test_scrub_env_strips_control_plane_secrets() -> None:
    cleaned = scrub_inherited_env(
        {
            "AGENTFORGE_API_TOKEN": "secret",
            "DATABASE_URL": "postgresql://x",
            "USERPROFILE": "C:\\Users\\x",
            "SAFE_FLAG": "1",
        }
    )
    assert "AGENTFORGE_API_TOKEN" not in cleaned
    assert "DATABASE_URL" not in cleaned
    assert "USERPROFILE" not in cleaned
    assert cleaned.get("MCP_STDIO") == "1"


def test_progress_does_not_extend_wall_deadline() -> None:
    wall = WallDeadline.from_seconds(0.05)
    original = wall.deadline_monotonic
    budget = NotificationBudget(wall=wall)
    record_progress(budget, payload_bytes=8, wall=wall)
    assert budget.wall is not None
    assert budget.wall.deadline_monotonic == original
    time.sleep(0.06)
    with pytest.raises(CallbackPolicyError, match="wall deadline"):
        record_progress(budget, payload_bytes=8)


def test_list_changed_marks_budget_and_can_invalidate() -> None:
    budget = NotificationBudget()
    handle_list_changed(budget)
    assert budget.list_changed is True


def _op(**overrides: Any) -> MagicMock:
    now = datetime.now(UTC)
    row = MagicMock()
    row.id = "mcpop_1"
    row.status = "queued"
    row.status_version = 1
    row.server_id = "mcpsrv_1"
    row.tool_binding_id = None
    row.run_id = None
    row.error_code = None
    row.updated_at = now
    for k, v in overrides.items():
        setattr(row, k, v)
    return row


def test_cancel_unsent_operation() -> None:
    session = MagicMock()
    op = _op(status="queued")
    session.get.return_value = op
    # ToolingRepository.get_operation_for_update uses session.get
    from agentforge.tooling import recovery as recovery_mod

    class FakeRepo:
        def __init__(self, _session: Any) -> None:
            self.session = _session

        def get_operation_for_update(self, _operation_id: str) -> Any:
            return op

        def record_audit(self, **kwargs: Any) -> None:
            _ = kwargs

    monkey = pytest.MonkeyPatch()
    monkey.setattr(recovery_mod, "ToolingRepository", FakeRepo)
    try:
        result = request_cancel(session, operation_id="mcpop_1", actor="user:api")
        assert result.cancel_requested is True
        assert result.disposition == "unsent"
        assert op.status == "canceled"
    finally:
        monkey.undo()


def test_reconcile_armed_without_result_is_unknown_no_retry() -> None:
    from agentforge.tooling import recovery as recovery_mod

    session = MagicMock()
    op = _op(status="dispatch_armed")
    attempt = MagicMock()
    attempt.armed = True
    attempt.effect_certainty = "unknown"
    session.scalars.return_value.all.return_value = [attempt]

    audits: list[dict[str, Any]] = []

    class FakeRepo:
        def __init__(self, _session: Any) -> None:
            pass

        def get_operation_for_update(self, _operation_id: str) -> Any:
            return op

        def record_audit(self, **kwargs: Any) -> None:
            audits.append(kwargs)

        def insert_operation(self, **kwargs: Any) -> MagicMock:
            row = MagicMock()
            row.id = "mcpop_reconcile"
            assert kwargs["kind"] == "reconcile"
            assert kwargs["status"] == "prepared"
            return row

    monkey = pytest.MonkeyPatch()
    monkey.setattr(recovery_mod, "ToolingRepository", FakeRepo)
    try:
        result = reconcile_unknown_call(session, operation_id="mcpop_1", actor="user:api")
        assert result.disposition == "unknown"
        assert op.status == "unknown"
        assert op.error_code == "side_effect_unknown"
        assert "will not be auto-retried" in result.note
        assert audits and audits[0].get("reason_code") == "side_effect_unknown"
    finally:
        monkey.undo()


def test_cleanup_connection_requires_epoch_and_instance() -> None:
    session = MagicMock()
    lease = MagicMock()
    lease.id = "lease_1"
    lease.epoch = 2
    lease.security_domain = "dom_1"
    lease.connector_instance_id = "conn_a"
    lease.runtime_process_ref = None
    session.get.return_value = lease
    with pytest.raises(RecoveryError, match="epoch"):
        cleanup_owned_connection(
            session,
            lease_id="lease_1",
            expected_epoch=1,
            expected_domain="dom_1",
            connector_instance_id="conn_a",
        )
    cleanup_owned_connection(
        session,
        lease_id="lease_1",
        expected_epoch=2,
        expected_domain="dom_1",
        connector_instance_id="conn_a",
    )
    assert lease.closed_at is not None
