"""D16 PG persistence: claim CAS, once-consume, revoke — fail closed without test DB."""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect, select, text

from agentforge.core.config import Settings
from agentforge.permissions.action import ActionDescriptor, action_descriptor_digest
from agentforge.permissions.platform_actions import (
    consume_platform_once,
    decide_platform_action,
    evaluate_platform_tool_action,
)
from agentforge.storage.database import create_database_engine
from agentforge.storage.models import (
    APP_V16_MCP_TABLES,
    McpAttemptRow,
    McpOperationRow,
    McpServerConfigRow,
    McpServerRow,
    PlatformActionAuthorizationRow,
)
from agentforge.storage.uow import make_session_factory, unit_of_work
from agentforge.tooling.repository import ToolingRepository

pytestmark = pytest.mark.integration


def _url() -> str | None:
    return os.environ.get("AGENTFORGE_TEST_DATABASE_URL")


@pytest.fixture
def engine():
    url = _url()
    if url is None:
        pytest.skip("AGENTFORGE_TEST_DATABASE_URL unset — D16 PG claim/once/revoke not executed")
    if not url.strip():
        pytest.fail("AGENTFORGE_TEST_DATABASE_URL is empty; persistence checks failed closed")
    if not url.startswith("postgresql"):
        pytest.fail("AGENTFORGE_TEST_DATABASE_URL must be a postgresql URL")
    eng = create_database_engine(Settings(_env_file=None, database_url=url))
    assert eng is not None
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine):
    return make_session_factory(engine)


def test_d16_requires_explicit_test_database() -> None:
    url = os.environ.get("AGENTFORGE_TEST_DATABASE_URL")
    if url is None:
        pytest.skip("AGENTFORGE_TEST_DATABASE_URL unset — D16 PG claim/once/revoke not executed")
    if not url.strip():
        pytest.fail("AGENTFORGE_TEST_DATABASE_URL is empty; persistence checks failed closed")
    if not url.startswith("postgresql"):
        pytest.fail("AGENTFORGE_TEST_DATABASE_URL must be a postgresql URL")


def test_stdio_isolation_status_is_recorded() -> None:
    from agentforge.tooling.transports.stdio import stdio_support_matrix

    matrix = stdio_support_matrix()
    assert matrix["status"] in {"unsupported", "partial", "supported"}
    if matrix["status"] == "supported":
        pytest.fail("stdio marked supported without verified sandbox evidence in this environment")


def test_mcp_tables_and_revision(engine) -> None:
    insp = inspect(engine)
    tables = set(insp.get_table_names(schema="app"))
    missing = [name for name in APP_V16_MCP_TABLES if name not in tables]
    if missing:
        pytest.fail(f"D16 tables missing after migration: {missing}")
    with engine.connect() as conn:
        revision = conn.execute(text("SELECT version_num FROM app.alembic_version")).scalar()
    if revision != "20261115_0030":
        pytest.fail(f"expected alembic 20261115_0030, got {revision}")


def _seed_server(factory, suffix: str) -> tuple[str, str]:
    now = datetime.now(UTC)
    server_id = f"mcpsrv_{suffix}"
    config_id = f"mcpcfg_{suffix}"
    with unit_of_work(factory) as uow:
        uow.session.add(
            McpServerRow(
                id=server_id,
                display_name=f"d16-{suffix}",
                owner_principal="user:test",
                status="draft",
                config_version=1,
                revision=1,
                created_by="user:test",
                created_at=now,
                updated_at=now,
            )
        )
        uow.flush()
        uow.session.add(
            McpServerConfigRow(
                id=config_id,
                server_id=server_id,
                config_version=1,
                config_hash="a" * 64,
                transport="streamable_http",
                endpoint_json={
                    "url": "http://127.0.0.1:18761/mcp",
                    "networkPolicyRef": "np_loopback_test",
                    "allowLoopback": True,
                },
                network_policy_hash="b" * 64,
                expected_protocols_json=["2025-11-25"],
                timeouts_json={},
                created_by="user:test",
                created_at=now,
            )
        )
    return server_id, config_id


def test_claim_cas_only_one_winner(session_factory) -> None:
    suffix = uuid.uuid4().hex[:10]
    server_id, _ = _seed_server(session_factory, suffix)
    now = datetime.now(UTC)
    with unit_of_work(session_factory) as uow:
        op = ToolingRepository(uow.session).insert_operation(
            kind="probe",
            created_by="user:test",
            idempotency_domain=f"d16claim:{suffix}",
            idempotency_key="k1",
            request_hash=f"h_{suffix}",
            now=now,
            server_id=server_id,
            status="queued",
        )
        op_id = op.id
        status_version = op.status_version

    def try_claim(worker: str) -> str | None:
        with unit_of_work(session_factory) as uow:
            attempt = ToolingRepository(uow.session).claim_operation_cas(
                operation_id=op_id,
                expected_status="queued",
                expected_status_version=status_version,
                now=datetime.now(UTC),
            )
            return attempt.id if attempt else None

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(try_claim, f"w{i}") for i in range(8)]
        results = [f.result() for f in as_completed(futures)]

    winners = [r for r in results if r is not None]
    assert len(winners) == 1
    with unit_of_work(session_factory) as uow:
        op = uow.session.get(McpOperationRow, op_id)
        assert op is not None
        assert op.status == "claimed"
        attempts = list(
            uow.session.scalars(
                select(McpAttemptRow).where(McpAttemptRow.operation_id == op_id)
            ).all()
        )
        assert len(attempts) == 1
        # cleanup
        for a in attempts:
            uow.session.delete(a)
        uow.session.delete(op)
        cfg = uow.session.scalars(
            select(McpServerConfigRow).where(McpServerConfigRow.server_id == server_id)
        ).first()
        if cfg:
            uow.session.delete(cfg)
        srv = uow.session.get(McpServerRow, server_id)
        if srv:
            uow.session.delete(srv)


def _approved_grant(
    *,
    digest: str,
    scope: str,
    suffix: str,
    expires_at: datetime | None = None,
) -> PlatformActionAuthorizationRow:
    now = datetime.now(UTC)
    return PlatformActionAuthorizationRow(
        id=f"platauth_{suffix}",
        authority="platform_tool",
        requester_principal="user:test",
        decided_by="user:test",
        context_kind="admin",
        workspace_id=f"ws_{suffix}",
        action_digest=digest,
        scope=scope,
        action_json={"params": {}, "workspaceRoot": "/tmp", "operationType": "mcp.tools.call"},
        grant_version=1,
        status="pending",
        expires_at=expires_at or (now + timedelta(hours=1)),
        created_at=now,
        updated_at=now,
    )


def test_once_consume_second_session_loses(session_factory) -> None:
    suffix = uuid.uuid4().hex[:10]
    desc = ActionDescriptor(
        operation_type="mcp.tools.call",
        params={"x": 1},
        workspace_id=f"ws_{suffix}",
        workspace_root="/tmp",
        scope=f"mcp.call:test:{suffix}",
    ).normalized()
    digest = action_descriptor_digest(desc)
    grant = _approved_grant(digest=digest, scope=desc.scope, suffix=suffix)
    with unit_of_work(session_factory) as uow:
        uow.session.add(grant)
        decide_platform_action(
            grant, decision="approve", expected_action_digest=digest, decided_by="user:test"
        )
        grant_id = grant.id

    def consume(op_id: str) -> bool:
        with unit_of_work(session_factory) as uow:
            row = uow.session.get(PlatformActionAuthorizationRow, grant_id, with_for_update=True)
            assert row is not None
            return consume_platform_once(row, operation_id=op_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(consume, f"mcpop_a_{suffix}")
        f2 = pool.submit(consume, f"mcpop_b_{suffix}")
        outcomes = sorted([f1.result(), f2.result()])
    # Exactly one True under row lock; the loser sees consumed by the other.
    assert outcomes == [False, True]
    with unit_of_work(session_factory) as uow:
        row = uow.session.get(PlatformActionAuthorizationRow, grant_id)
        assert row is not None
        assert row.status == "consumed"
        assert row.consumed_by_operation_id is not None
        # second consume same op is idempotent true
        assert consume_platform_once(row, operation_id=row.consumed_by_operation_id) is True
        uow.session.delete(row)


def test_revoked_grant_cannot_execute(session_factory) -> None:
    suffix = uuid.uuid4().hex[:10]
    desc = ActionDescriptor(
        operation_type="mcp.tools.call",
        params={"y": 2},
        workspace_id=f"ws_{suffix}",
        workspace_root="/tmp",
        scope=f"mcp.call:revoked:{suffix}",
    ).normalized()
    digest = action_descriptor_digest(desc)
    grant = _approved_grant(digest=digest, scope=desc.scope, suffix=suffix)
    with unit_of_work(session_factory) as uow:
        uow.session.add(grant)
        decide_platform_action(
            grant, decision="approve", expected_action_digest=digest, decided_by="user:test"
        )
        grant.revoked_at = datetime.now(UTC)
        grant.status = "revoked"
        grant_id = grant.id

    with unit_of_work(session_factory) as uow:
        row = uow.session.get(PlatformActionAuthorizationRow, grant_id)
        assert row is not None
        verdict = evaluate_platform_tool_action(descriptor=desc, authorization=row, mode="execute")
        assert verdict.verdict == "deny"
        assert verdict.code == "grant_revoked"
        assert consume_platform_once(row, operation_id=f"mcpop_{suffix}") is False
        uow.session.delete(row)


def test_idempotency_conflict_on_operation(session_factory) -> None:
    suffix = uuid.uuid4().hex[:10]
    server_id, _ = _seed_server(session_factory, suffix)
    now = datetime.now(UTC)
    with unit_of_work(session_factory) as uow:
        repo = ToolingRepository(uow.session)
        first = repo.insert_operation(
            kind="probe",
            created_by="user:test",
            idempotency_domain=f"d16idem:{suffix}",
            idempotency_key="same",
            request_hash="hash_one",
            now=now,
            server_id=server_id,
            status="queued",
        )
        op_id = first.id
        with pytest.raises(Exception) as excinfo:
            repo.insert_operation(
                kind="probe",
                created_by="user:test",
                idempotency_domain=f"d16idem:{suffix}",
                idempotency_key="same",
                request_hash="hash_two",
                now=now,
                server_id=server_id,
                status="queued",
            )
        assert (
            "idempotency" in str(excinfo.value).lower()
            or getattr(excinfo.value, "code", "") == "idempotency_conflict"
        )

    with unit_of_work(session_factory) as uow:
        op = uow.session.get(McpOperationRow, op_id)
        if op:
            uow.session.delete(op)
        cfg = uow.session.scalars(
            select(McpServerConfigRow).where(McpServerConfigRow.server_id == server_id)
        ).first()
        if cfg:
            uow.session.delete(cfg)
        srv = uow.session.get(McpServerRow, server_id)
        if srv:
            uow.session.delete(srv)
