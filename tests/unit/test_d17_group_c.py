"""D17-11..16: inbox boundary, stop evidence, recovery, limits, queue constants."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from agentforge.builtin.inbox import apply_message_at_boundary, claim_inbox_batch
from agentforge.builtin.limits import (
    ExecutionLimits,
    LimitCounters,
    check_execution_limits,
    detect_repeated_failure,
    reserve_step_budget,
)
from agentforge.builtin.recovery import classify_interrupted_step, resume_bound_session
from agentforge.builtin.repository import BuiltinRepository
from agentforge.builtin.stop_coordinator import (
    collect_stop_evidence,
    confirm_quiescence,
    request_builtin_stop,
)
from agentforge.builtin.worker import probe_builtin_worker, wake_builtin_session
from agentforge.core.config import Settings
from agentforge.queue.constants import (
    BUILTIN_INTENTS,
    INTENT_BUILTIN_SESSION_STEP,
    INTENT_BUILTIN_SESSION_STOP,
    INTENT_BUILTIN_SESSION_WAKE,
)
from agentforge.storage.models import (
    BuiltinEventRow,
    BuiltinInboxRow,
    BuiltinSessionLeaseRow,
    BuiltinSessionRow,
    BuiltinStepRow,
    BuiltinStopReportRow,
    BuiltinWaitRow,
)


class _MemSession:
    def __init__(self) -> None:
        self.store: dict[tuple[type, str], Any] = {}
        self.added: list[Any] = []
        self._sessions_by_ref: dict[str, BuiltinSessionRow] = {}
        self._inbox: list[BuiltinInboxRow] = []
        self._steps: list[BuiltinStepRow] = []
        self._events: list[BuiltinEventRow] = []
        self._waits: list[BuiltinWaitRow] = []

    def add(self, row: Any) -> None:
        self.added.append(row)
        if isinstance(row, BuiltinSessionRow):
            self.store[(BuiltinSessionRow, row.id)] = row
            self._sessions_by_ref[row.session_ref] = row
        elif isinstance(row, BuiltinSessionLeaseRow):
            self.store[(BuiltinSessionLeaseRow, row.session_id)] = row
        elif isinstance(row, BuiltinInboxRow):
            self._inbox.append(row)
            self.store[(BuiltinInboxRow, row.id)] = row
        elif isinstance(row, BuiltinStepRow):
            self._steps.append(row)
        elif isinstance(row, BuiltinEventRow):
            self._events.append(row)
        elif isinstance(row, BuiltinWaitRow):
            self._waits.append(row)
        elif isinstance(row, BuiltinStopReportRow):
            self.store[(BuiltinStopReportRow, row.id)] = row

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
            return next(iter(self._sessions_by_ref.values()), None)
        if "builtin_steps" in text:
            return self._steps[0] if self._steps else None
        if "builtin_waits" in text:
            return next((w for w in self._waits if w.status == "open"), None)
        if "builtin_events" in text and "max" in text:
            return max((e.sequence for e in self._events), default=0)
        return None

    def scalars(self, stmt: Any) -> Any:
        class _R:
            def __init__(self, rows: list[Any]) -> None:
                self._rows = rows

            def all(self) -> list[Any]:
                return list(self._rows)

            def __iter__(self):
                return iter(self._rows)

        text = str(stmt).lower()
        if "builtin_inbox" in text:
            return _R([r for r in self._inbox if r.status in {"received", "queued"}])
        if "builtin_steps" in text:
            return _R(self._steps)
        if "builtin_events" in text:
            return _R(self._events)
        return _R([])


def _session_row() -> BuiltinSessionRow:
    now = datetime.now(UTC)
    return BuiltinSessionRow(
        id="bsess_c1",
        session_ref="bsref_c1",
        instance_id="inst_c1",
        workspace_id="ws_c1",
        environment_id="env",
        profile_id="p",
        profile_config_version=1,
        thread_namespace="builtin:bsess_c1",
        engine="langchain_bounded_v1",
        toolset_version="builtin-restricted-v1",
        framework_fingerprint="x",
        status="active",
        worker_epoch=1,
        execution_generation=1,
        created_at=now,
        updated_at=now,
    )


def test_inbox_rejects_untrusted_stage_release() -> None:
    session = _MemSession()
    session.add(_session_row())
    session.add(
        BuiltinInboxRow(
            id="binbox_1",
            session_id="bsess_c1",
            delivery_id="del_rel",
            message_type="stage.release",
            receipt_ref="brecv_1",
            status="received",
        )
    )
    repo = BuiltinRepository(session)  # type: ignore[arg-type]
    out = apply_message_at_boundary(
        repo, session_id="bsess_c1", inbox_id="binbox_1", source="model"
    )
    assert out["status"] == "rejected"


def test_claim_and_consume_assignment() -> None:
    session = _MemSession()
    session.add(_session_row())
    session.add(
        BuiltinInboxRow(
            id="binbox_2",
            session_id="bsess_c1",
            delivery_id="del_task",
            message_type="task.assignment",
            receipt_ref="brecv_2",
            status="received",
        )
    )
    repo = BuiltinRepository(session)  # type: ignore[arg-type]
    claimed = claim_inbox_batch(repo, session_id="bsess_c1")
    assert len(claimed) == 1
    out = apply_message_at_boundary(
        repo, session_id="bsess_c1", inbox_id="binbox_2", source="platform"
    )
    assert out["status"] == "succeeded"
    assert out["action"] == "start_or_bind_work_package"


def test_stop_evidence_blocks_when_open_steps() -> None:
    session = _MemSession()
    session.add(_session_row())
    session.add(BuiltinSessionLeaseRow(session_id="bsess_c1", owner=None, epoch=1, cas_version=1))
    session.add(
        BuiltinStepRow(
            id="bstep_open",
            session_id="bsess_c1",
            logical_step_id="s1",
            kind="tool",
            status="dispatched",
            request_hash="a" * 64,
        )
    )
    evidence = collect_stop_evidence(session, session_id="bsess_c1")  # type: ignore[arg-type]
    assert evidence["writesQuiesced"] is False
    assert any("open_steps" in r for r in evidence["unknownReasons"])


def test_confirm_quiescence_when_clean() -> None:
    session = _MemSession()
    row = _session_row()
    row.status = "quiescing"
    row.control_request = "stop:op1"
    session.add(row)
    session.add(BuiltinSessionLeaseRow(session_id="bsess_c1", owner=None, epoch=2, cas_version=2))
    request_builtin_stop(session, session_id="bsess_c1", operation_id="op1")  # type: ignore[arg-type]
    out = confirm_quiescence(session, session_id="bsess_c1")  # type: ignore[arg-type]
    assert out["status"] == "succeeded"
    assert out["writesQuiesced"] is True
    assert session.get(BuiltinSessionRow, "bsess_c1").status == "stopped"


def test_classify_unknown_side_effect() -> None:
    session = _MemSession()
    session.add(_session_row())
    session.add(
        BuiltinStepRow(
            id="bstep_u",
            session_id="bsess_c1",
            logical_step_id="model_1",
            kind="model",
            status="unknown",
            request_hash="b" * 64,
            model_call_id="mcall_1",
        )
    )
    kind = classify_interrupted_step(
        session,
        session_id="bsess_c1",
        logical_step_id="model_1",  # type: ignore[arg-type]
    )
    assert kind["kind"] == "unknown_side_effect"


def test_resume_fingerprint_mismatch() -> None:
    session = _MemSession()
    row = _session_row()
    row.framework_fingerprint = "other"
    session.add(row)
    session.add(BuiltinSessionLeaseRow(session_id="bsess_c1", owner=None, epoch=1, cas_version=1))
    out = resume_bound_session(session, session_ref="bsref_c1")  # type: ignore[arg-type]
    assert out["status"] == "needs_reconciliation"


def test_limits_and_repeated_failure() -> None:
    counters = LimitCounters()
    limits = ExecutionLimits(max_model_calls=2, max_repeated_failure=2)
    reserve_step_budget(counters=counters, limits=limits, kind="model")
    reserve_step_budget(counters=counters, limits=limits, kind="model")
    with pytest.raises(RuntimeError):
        reserve_step_budget(counters=counters, limits=limits, kind="model")
    detect_repeated_failure(counters, "deny:x")
    detect_repeated_failure(counters, "deny:x")
    detect_repeated_failure(counters, "deny:x")
    assert check_execution_limits(counters, limits)


def test_probe_and_wake_and_queue_constants() -> None:
    probe = probe_builtin_worker(Settings(builtin_executor_enabled=False))
    assert probe["status"] == "disabled"
    assert INTENT_BUILTIN_SESSION_STEP in BUILTIN_INTENTS
    assert INTENT_BUILTIN_SESSION_WAKE in BUILTIN_INTENTS
    assert INTENT_BUILTIN_SESSION_STOP in BUILTIN_INTENTS

    session = _MemSession()
    session.add(_session_row())
    out = wake_builtin_session(session, session_id="bsess_c1", epoch=1)  # type: ignore[arg-type]
    assert out["status"] == "accepted"
