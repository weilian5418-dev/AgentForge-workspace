"""D17-02 repository idempotency helpers (in-memory session)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from agentforge.builtin.repository import BuiltinRepository, BuiltinRepositoryError
from agentforge.storage.models import (
    BuiltinEventRow,
    BuiltinInboxRow,
    BuiltinSessionLeaseRow,
    BuiltinSessionRow,
    BuiltinStepRow,
)


class _MemSession:
    def __init__(self) -> None:
        self.store: dict[tuple[type, str], Any] = {}
        self.added: list[Any] = []
        self._sessions_by_ref: dict[str, BuiltinSessionRow] = {}
        self._inbox_by_delivery: dict[str, BuiltinInboxRow] = {}
        self._steps: list[BuiltinStepRow] = []
        self._events: list[BuiltinEventRow] = []

    def add(self, row: Any) -> None:
        self.added.append(row)
        if isinstance(row, BuiltinSessionRow):
            self.store[(BuiltinSessionRow, row.id)] = row
            self._sessions_by_ref[row.session_ref] = row
        elif isinstance(row, BuiltinSessionLeaseRow):
            self.store[(BuiltinSessionLeaseRow, row.session_id)] = row
        elif isinstance(row, BuiltinInboxRow):
            self._inbox_by_delivery[row.delivery_id] = row
        elif isinstance(row, BuiltinStepRow):
            self._steps.append(row)
        elif isinstance(row, BuiltinEventRow):
            self._events.append(row)

    def flush(self) -> None:
        now = datetime.now(UTC)
        for row in self.added:
            if hasattr(row, "created_at") and getattr(row, "created_at", None) is None:
                row.created_at = now
            if hasattr(row, "updated_at") and getattr(row, "updated_at", None) is None:
                row.updated_at = now

    def get(self, model: type, key: str) -> Any | None:
        return self.store.get((model, key))

    def scalar(self, stmt: Any) -> Any | None:
        text = str(stmt).lower()
        if "builtin_sessions" in text and "session_ref" in text:
            for row in self._sessions_by_ref.values():
                return row
            return None
        if "builtin_inbox" in text and "delivery" in text:
            for row in self._inbox_by_delivery.values():
                return row
            return None
        if "builtin_steps" in text:
            return self._steps[0] if self._steps else None
        if "builtin_events" in text and "max" in text:
            return max((e.sequence for e in self._events), default=0)
        return None


def test_create_bound_session_idempotent_on_operation() -> None:
    session = _MemSession()
    repo = BuiltinRepository(session)  # type: ignore[arg-type]
    first = repo.create_bound_session(
        instance_id="inst_1",
        workspace_id="ws_1",
        environment_id="env_1",
        profile_id="prof_1",
        profile_config_version=1,
        operation_id="op_create_1",
    )
    second = repo.create_bound_session(
        instance_id="inst_1",
        workspace_id="ws_1",
        environment_id="env_1",
        profile_id="prof_1",
        profile_config_version=1,
        operation_id="op_create_1",
    )
    assert first.session_id == second.session_id
    assert first.session_ref == "bsref_op_create_1"
    assert any(isinstance(r, BuiltinSessionLeaseRow) for r in session.added)


def test_inbox_receipt_idempotent() -> None:
    session = _MemSession()
    repo = BuiltinRepository(session)  # type: ignore[arg-type]
    view = repo.create_bound_session(
        instance_id="inst_1",
        workspace_id="ws_1",
        environment_id="env_1",
        profile_id="prof_1",
        profile_config_version=1,
        operation_id="op_inbox_1",
    )
    # Clear force-return so subsequent scalar lookups use inbox map
    session._sessions_by_ref.clear()  # noqa: SLF001
    r1 = repo.append_inbox_receipt(
        session_id=view.session_id,
        delivery_id="del_1",
        message_type="task.assignment",
    )
    r2 = repo.append_inbox_receipt(
        session_id=view.session_id,
        delivery_id="del_1",
        message_type="task.assignment",
    )
    assert r1.receipt_ref == r2.receipt_ref
    assert r1.status == "received"


def test_step_conflict_on_hash_mismatch() -> None:
    session = _MemSession()
    repo = BuiltinRepository(session)  # type: ignore[arg-type]
    view = repo.create_bound_session(
        instance_id="inst_1",
        workspace_id="ws_1",
        environment_id="env_1",
        profile_id="prof_1",
        profile_config_version=1,
        operation_id="op_step_1",
    )
    session._sessions_by_ref.clear()  # noqa: SLF001
    repo.insert_step_idempotently(
        session_id=view.session_id,
        logical_step_id="step_1",
        kind="model",
        request_hash="a" * 64,
    )
    with pytest.raises(BuiltinRepositoryError) as exc:
        repo.insert_step_idempotently(
            session_id=view.session_id,
            logical_step_id="step_1",
            kind="model",
            request_hash="b" * 64,
        )
    assert exc.value.code == "STEP_IDEMPOTENCY_CONFLICT"
