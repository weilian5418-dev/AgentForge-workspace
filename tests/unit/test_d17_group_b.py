"""D17-06..10 unit coverage: adapter receipt, tools, auth, graph, leases."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentforge.adapters.builtin_agent import BuiltinAgentAdapter
from agentforge.builtin.authorization import (
    BUILTIN_AUTHORITY,
    build_builtin_action,
    evaluate_builtin_action,
    open_action_wait,
    resolve_matching_decision,
)
from agentforge.builtin.control_bridge import SessionBuiltinControlBridge
from agentforge.builtin.graph_factory import (
    BuiltinGraphError,
    assert_graph_toolset,
    build_registered_toolset_for_broker,
    resolve_runtime_context,
)
from agentforge.builtin.leases import claim_session_slice, release_session_lease
from agentforge.builtin.tools import REGISTERED_TOOL_NAMES, tool_definitions_for_gateway
from agentforge.core.config import Settings
from agentforge.permissions.platform_actions import resolve_tool_subject
from agentforge.runner.profiles import execute_profile
from agentforge.storage.models import (
    BuiltinEventRow,
    BuiltinInboxRow,
    BuiltinSessionLeaseRow,
    BuiltinSessionRow,
    BuiltinStepRow,
    BuiltinWaitRow,
    PlatformActionAuthorizationRow,
)


class _MemSession:
    def __init__(self) -> None:
        self.store: dict[tuple[type, str], Any] = {}
        self.added: list[Any] = []
        self._sessions_by_ref: dict[str, BuiltinSessionRow] = {}
        self._inbox_by_delivery: dict[str, BuiltinInboxRow] = {}
        self._steps: list[BuiltinStepRow] = []
        self._events: list[BuiltinEventRow] = []
        self._auths: list[PlatformActionAuthorizationRow] = []
        self._waits: list[BuiltinWaitRow] = []
        self._leases: dict[str, BuiltinSessionLeaseRow] = {}

    def add(self, row: Any) -> None:
        self.added.append(row)
        if isinstance(row, BuiltinSessionRow):
            self.store[(BuiltinSessionRow, row.id)] = row
            self._sessions_by_ref[row.session_ref] = row
        elif isinstance(row, BuiltinSessionLeaseRow):
            self._leases[row.session_id] = row
            self.store[(BuiltinSessionLeaseRow, row.session_id)] = row
        elif isinstance(row, BuiltinInboxRow):
            self._inbox_by_delivery[row.delivery_id] = row
        elif isinstance(row, BuiltinStepRow):
            self._steps.append(row)
            self.store[(BuiltinStepRow, row.id)] = row
        elif isinstance(row, BuiltinEventRow):
            self._events.append(row)
        elif isinstance(row, PlatformActionAuthorizationRow):
            self._auths.append(row)
            self.store[(PlatformActionAuthorizationRow, row.id)] = row
        elif isinstance(row, BuiltinWaitRow):
            self._waits.append(row)

    def flush(self) -> None:
        now = datetime.now(UTC)
        for row in self.added:
            if hasattr(row, "created_at") and getattr(row, "created_at", None) is None:
                row.created_at = now
            if hasattr(row, "updated_at") and getattr(row, "updated_at", None) is None:
                row.updated_at = now

    def get(self, model: type, key: str) -> Any | None:
        return self.store.get((model, key))

    def expire(self, _obj: Any) -> None:
        return None

    def execute(self, stmt: Any) -> Any:
        class _Res:
            def __init__(self, n: int) -> None:
                self.rowcount = n

        text = str(stmt).lower()
        if "builtin_session_leases" not in text:
            return _Res(0)
        # Best-effort interpret claim vs release from compiled SQL text.
        for lease in self._leases.values():
            if "owner" in text and "null" in text.replace(" ", ""):
                # release path often sets owner NULL
                if "epoch" in text:
                    lease.owner = None
                    lease.expires_at = datetime.now(UTC)
                    return _Res(1)
            lease.owner = "worker-a"
            lease.epoch = max(1, (lease.epoch or 0) + 1)
            lease.cas_version = (lease.cas_version or 1) + 1
            lease.expires_at = datetime.now(UTC)
            return _Res(1)
        return _Res(0)

    def scalar(self, stmt: Any) -> Any | None:
        text = str(stmt).lower()
        if "builtin_sessions" in text and "session_ref" in text:
            return next(iter(self._sessions_by_ref.values()), None)
        if "builtin_inbox" in text:
            return next(iter(self._inbox_by_delivery.values()), None)
        if "builtin_steps" in text:
            return self._steps[0] if self._steps else None
        if "builtin_events" in text and "max" in text:
            return max((e.sequence for e in self._events), default=0)
        if "platform_action_authorizations" in text:
            return self._auths[0] if self._auths else None
        if "builtin_waits" in text:
            return next((w for w in self._waits if w.status == "open"), None)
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
        if "builtin_events" in text:
            return _R(self._events)
        if "builtin_steps" in text:
            return _R(self._steps)
        return _R([])


def test_submit_task_returns_received_receipt() -> None:
    session = _MemSession()
    settings = Settings(builtin_executor_enabled=True)
    bridge = SessionBuiltinControlBridge(session, settings)  # type: ignore[arg-type]
    adapter = BuiltinAgentAdapter(settings, control=bridge)
    created = adapter.create_session(
        profile_id="builtin_default",
        workspace_id="ws_1",
        operation_id="op_b1",
        context={"instanceId": "inst_1", "environmentId": "env_1"},
    )
    assert created["status"] == "succeeded"
    session_ref = created["sessionRef"]
    # Force session lookup for subsequent ops
    result = adapter.submit_task(
        session_ref=session_ref,
        payload={
            "deliveryId": "del_b1",
            "messageType": "task.assignment",
            "payload": {"text": "fix a.md"},
        },
    )
    assert result["status"] == "received"
    assert result["receiptRef"].startswith("brecv_")
    # Idempotent redelivery
    again = adapter.submit_task(
        session_ref=session_ref,
        payload={
            "deliveryId": "del_b1",
            "messageType": "task.assignment",
            "payload": {"text": "fix a.md"},
        },
    )
    assert again["receiptRef"] == result["receiptRef"]


def test_feature_off_submit_unsupported() -> None:
    adapter = BuiltinAgentAdapter(Settings(builtin_executor_enabled=False))
    assert adapter.submit_task(session_ref="x", payload={})["status"] == "unsupported"


def test_atomic_write_expected_hash(tmp_path: Path) -> None:
    path = tmp_path / "outputs" / "summary.md"
    path.parent.mkdir(parents=True)
    old = b"# Summary\n\nDraft.\n"
    path.write_bytes(old)
    old_hash = hashlib.sha256(old).hexdigest()
    out = execute_profile(
        "atomic_write",
        workspace_root=tmp_path,
        params={
            "path": "outputs/summary.md",
            "expectedOldHash": old_hash,
            "content": "# Summary\n\nReviewed draft.\n",
        },
    )
    assert out["status"] == "succeeded"
    assert path.read_text(encoding="utf-8") == "# Summary\n\nReviewed draft.\n"

    stale = execute_profile(
        "atomic_write",
        workspace_root=tmp_path,
        params={
            "path": "outputs/summary.md",
            "expectedOldHash": old_hash,
            "content": "nope",
        },
    )
    assert stale["status"] == "failed"
    assert stale["errorCode"] == "STALE_INPUT"


def test_run_check_blocks_unknown_pytest(tmp_path: Path) -> None:
    out = execute_profile(
        "run_approved_check",
        workspace_root=tmp_path,
        params={"check": "pytest", "path": "x"},
    )
    assert out["status"] == "blocked"


def test_builtin_action_ask_then_approve() -> None:
    session = _MemSession()
    subject = resolve_tool_subject(
        principal="user:test",
        workspace_id="ws",
        workspace_root="/tmp/ws",
        run_id="run_1",
        instance_id="inst_1",
        session_ref="bsref_1",
    )
    descriptor = build_builtin_action(
        subject=subject,
        operation_type="builtin.file.write",
        params={"path": "a.md", "expectedOldHash": "a" * 64, "content": "x"},
        scope="builtin",
    )
    pre = evaluate_builtin_action(descriptor=descriptor, authorization=None, mode="preflight")
    assert pre.verdict == "ask"
    wait = open_action_wait(
        session,  # type: ignore[arg-type]
        session_id="bsess_1",
        descriptor=descriptor,
        principal="user:test",
        run_id="run_1",
        role_id=None,
    )
    assert wait["status"] == "pending"
    auth = session.get(PlatformActionAuthorizationRow, wait["requestId"])
    assert auth is not None
    assert auth.authority == BUILTIN_AUTHORITY
    decided = resolve_matching_decision(
        session,  # type: ignore[arg-type]
        session_ref="bsref_1",
        request_id=wait["requestId"],
        decision="approve",
    )
    assert decided["status"] == "succeeded"
    assert decided["nativeConfirmed"] is False


def test_graph_toolset_rejects_extra_tools() -> None:
    tools = build_registered_toolset_for_broker(lambda n, a: "ok")
    assert_graph_toolset(tools)

    class _Fake:
        name = "bash"

    with pytest.raises(BuiltinGraphError):
        assert_graph_toolset([*tools, _Fake()])


def test_tool_definitions_cover_registered_names() -> None:
    defs = tool_definitions_for_gateway()
    names = {d["function"]["name"] for d in defs}
    assert names == set(REGISTERED_TOOL_NAMES)


def test_resolve_runtime_context_toolset() -> None:
    ctx = resolve_runtime_context(session_id="s1", session_ref="r1")
    assert ctx["toolset_version"] == "builtin-restricted-v1"
    assert len(ctx["toolset_hash"]) == 64


def test_lease_claim_and_release() -> None:
    session = _MemSession()
    session.add(
        BuiltinSessionRow(
            id="bsess_lease",
            session_ref="bsref_lease",
            instance_id="inst",
            workspace_id="ws",
            environment_id="env",
            profile_id="p",
            profile_config_version=1,
            thread_namespace="builtin:bsess_lease",
            engine="langchain_bounded_v1",
            toolset_version="builtin-restricted-v1",
            framework_fingerprint="x",
            status="active",
        )
    )
    # Seed empty lease
    session.add(
        BuiltinSessionLeaseRow(session_id="bsess_lease", owner=None, epoch=0, cas_version=1)
    )
    fence = claim_session_slice(session, session_id="bsess_lease", owner="worker-a")  # type: ignore[arg-type]
    assert fence.owner == "worker-a"
    assert fence.epoch >= 1
    release_session_lease(session, fence)  # type: ignore[arg-type]


def _broker_for_deny(tmp_path: Path, session: _MemSession) -> Any:
    from agentforge.builtin.repository import BuiltinRepository
    from agentforge.builtin.tool_broker import BrokerRuntime, BuiltinToolBroker
    from agentforge.permissions.platform_actions import resolve_tool_subject

    subject = resolve_tool_subject(
        principal="user:test",
        workspace_id="ws",
        workspace_root=str(tmp_path),
        run_id="run_deny",
        instance_id="inst_deny",
        session_ref="bsref_deny",
    )
    return BuiltinToolBroker(
        BrokerRuntime(
            session=session,  # type: ignore[arg-type]
            repo=BuiltinRepository(session),  # type: ignore[arg-type]
            subject=subject,
            workspace_root=tmp_path,
            session_id="bsess_deny",
        )
    )


def _seed_auth(
    session: _MemSession,
    *,
    digest: str,
    status: str,
    user_decision: str | None,
    expires_at: datetime,
    revoked_at: datetime | None = None,
) -> PlatformActionAuthorizationRow:
    row = PlatformActionAuthorizationRow(
        id=f"bauth_{status}",
        authority=BUILTIN_AUTHORITY,
        requester_principal="user:test",
        context_kind="run",
        run_id="run_deny",
        instance_id="inst_deny",
        session_ref="bsref_deny",
        workspace_id="ws",
        action_digest=digest,
        scope="builtin",
        action_json={"operationType": "builtin.file.list", "params": {"path": "."}},
        grant_version=1,
        status=status,
        user_decision=user_decision,
        expires_at=expires_at,
        revoked_at=revoked_at,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session.add(row)
    return row


def test_broker_invoke_denies_expired_without_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from agentforge.builtin.authorization import build_builtin_action
    from agentforge.permissions.action import action_descriptor_digest
    from agentforge.permissions.platform_actions import resolve_tool_subject

    session = _MemSession()
    broker = _broker_for_deny(tmp_path, session)
    subject = resolve_tool_subject(
        principal="user:test",
        workspace_id="ws",
        workspace_root=str(tmp_path),
        run_id="run_deny",
        instance_id="inst_deny",
        session_ref="bsref_deny",
    )
    descriptor = build_builtin_action(
        subject=subject,
        operation_type="builtin.file.list",
        params={"path": "."},
        scope="builtin",
    )
    digest = action_descriptor_digest(descriptor)
    _seed_auth(
        session,
        digest=digest,
        status="approved",
        user_decision="approve",
        expires_at=datetime.now(UTC).replace(year=2000),
    )
    calls: list[str] = []
    monkeypatch.setattr(
        "agentforge.builtin.tool_broker.execute_profile",
        lambda *a, **k: calls.append("execute") or {"status": "succeeded"},
    )
    payload = json.loads(broker.invoke("list_paths", {"path": "."}))
    assert payload["status"] == "denied"
    assert payload["reason"] == "grant_expired"
    assert calls == []


def test_broker_invoke_denies_revoked_without_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from agentforge.builtin.authorization import build_builtin_action
    from agentforge.permissions.action import action_descriptor_digest
    from agentforge.permissions.platform_actions import resolve_tool_subject

    session = _MemSession()
    broker = _broker_for_deny(tmp_path, session)
    subject = resolve_tool_subject(
        principal="user:test",
        workspace_id="ws",
        workspace_root=str(tmp_path),
        run_id="run_deny",
        instance_id="inst_deny",
        session_ref="bsref_deny",
    )
    descriptor = build_builtin_action(
        subject=subject,
        operation_type="builtin.file.list",
        params={"path": "."},
        scope="builtin",
    )
    digest = action_descriptor_digest(descriptor)
    _seed_auth(
        session,
        digest=digest,
        status="revoked",
        user_decision="approve",
        expires_at=datetime.now(UTC).replace(year=2099),
        revoked_at=datetime.now(UTC),
    )
    calls: list[str] = []
    monkeypatch.setattr(
        "agentforge.builtin.tool_broker.execute_profile",
        lambda *a, **k: calls.append("execute") or {"status": "succeeded"},
    )
    payload = json.loads(broker.invoke("list_paths", {"path": "."}))
    assert payload["status"] == "denied"
    assert payload["reason"] == "grant_revoked"
    assert calls == []


def test_broker_ask_interrupts_before_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from langgraph.errors import GraphInterrupt

    session = _MemSession()
    broker = _broker_for_deny(tmp_path, session)
    calls: list[str] = []
    monkeypatch.setattr(
        "agentforge.builtin.tool_broker.execute_profile",
        lambda *a, **k: calls.append("execute") or {"status": "succeeded"},
    )

    def _boom(value: Any) -> Any:
        raise GraphInterrupt(())

    monkeypatch.setattr("agentforge.builtin.tool_broker.interrupt", _boom)
    with pytest.raises(GraphInterrupt):
        broker.invoke("list_paths", {"path": "."})
    assert calls == []
    assert any(isinstance(row, PlatformActionAuthorizationRow) for row in session.added)


def test_broker_resume_after_approve_executes_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    session = _MemSession()
    broker = _broker_for_deny(tmp_path, session)
    calls: list[str] = []
    monkeypatch.setattr(
        "agentforge.builtin.tool_broker.execute_profile",
        lambda *a, **k: calls.append("execute") or {"status": "succeeded", "paths": []},
    )

    def _approve_on_interrupt(value: Any) -> Any:
        assert value["kind"] == "builtin_action_approval"
        auth = session.get(PlatformActionAuthorizationRow, value["requestId"])
        assert auth is not None
        auth.status = "approved"
        auth.user_decision = "approve"
        auth.decided_at = datetime.now(UTC)
        return {"decision": "approve"}

    monkeypatch.setattr("agentforge.builtin.tool_broker.interrupt", _approve_on_interrupt)
    payload = json.loads(broker.invoke("list_paths", {"path": "."}))
    assert payload["status"] == "succeeded"
    assert calls == ["execute"]

    # Already-consumed grant: consume fails and must not re-execute.
    again = json.loads(broker.invoke("list_paths", {"path": "."}))
    assert again["status"] == "denied"
    assert again["reason"] == "grant_consume_failed"
    assert calls == ["execute"]
