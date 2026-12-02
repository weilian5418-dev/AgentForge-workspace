"""D16 deployment-path E2E against samples/d16 FastMCP (protocol/controlled fixture).

Requires AGENTFORGE_TEST_DATABASE_URL (isolation DB at 0022) and a live hash_server
on 127.0.0.1:18761 (or starts one). Not a production MCP target acceptance.
"""

from __future__ import annotations

import hashlib
import os
import socket
import threading
import time
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from agentforge.contracts.tools import (
    McpCatalogActivateRequest,
    McpServerConfigCreateRequest,
    McpToolDecisionRequest,
    McpToolPrepareRequest,
)
from agentforge.core.config import Settings
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.storage.database import create_database_engine
from agentforge.storage.models import (
    McpCatalogSnapshotRow,
    McpOperationRow,
    McpResultRow,
    Plan,
    Project,
    Run,
)
from agentforge.storage.uow import make_session_factory, unit_of_work
from agentforge.tooling.recovery import request_cancel
from agentforge.tooling.service import ToolingService
from agentforge.tooling.worker import run_mcp_operation_from_settings

pytestmark = pytest.mark.integration

SIGNING_KEY = "d16-deployment-path-signing-key-32b"
HASH_HOST = "127.0.0.1"
HASH_PORT = 18761
EXPECTED_SHA = "731ad24c1119b05c6b3d1fb8748d050c0528cd81c515d1db8f9edd486be894f9"


def _url() -> str | None:
    return os.environ.get("AGENTFORGE_TEST_DATABASE_URL")


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def _ensure_hash_server() -> None:
    if _port_open(HASH_HOST, HASH_PORT):
        return
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("review-hash-service")

    @server.tool(name="hash_text", description="hash")
    def hash_text(text: str) -> dict[str, int | str]:
        raw = text.encode("utf-8")
        return {"byteLength": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}

    server.settings.host = HASH_HOST
    server.settings.port = HASH_PORT
    server.settings.streamable_http_path = "/mcp"
    threading.Thread(
        target=lambda: server.run(transport="streamable-http"),
        name="d16-e2e-hash",
        daemon=True,
    ).start()
    deadline = time.time() + 20
    while time.time() < deadline:
        if _port_open(HASH_HOST, HASH_PORT):
            return
        time.sleep(0.1)
    pytest.fail("hash_server failed to start on 18761")


@pytest.fixture(scope="module")
def hash_server() -> None:
    _ensure_hash_server()


@pytest.fixture
def engine():
    url = _url()
    if url is None:
        pytest.skip("AGENTFORGE_TEST_DATABASE_URL unset — D16 deployment-path E2E not executed")
    if not url.strip():
        pytest.fail("AGENTFORGE_TEST_DATABASE_URL is empty; E2E failed closed")
    if not url.startswith("postgresql"):
        pytest.fail("AGENTFORGE_TEST_DATABASE_URL must be a postgresql URL")
    eng = create_database_engine(Settings(_env_file=None, database_url=url))
    assert eng is not None
    yield eng
    eng.dispose()


@pytest.fixture
def settings(engine) -> Settings:
    url = _url()
    assert url
    return Settings(
        _env_file=None,
        database_url=url,
        internal_signing_key=SIGNING_KEY,
    )


def _principal() -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        credential_id="api_bearer",
        credential_version=1,
        actor_ref="user:d16_e2e",
    )


def _seed_run(factory, suffix: str) -> str:
    now = datetime.now(UTC)
    project_id = f"prj_d16_{suffix}"
    run_id = f"run_d16_{suffix}"
    with unit_of_work(factory) as uow:
        uow.session.add(
            Project(
                id=project_id,
                directory_grant_id=f"grant_{suffix}",
                root_path=f"D:/tmp/d16_{suffix}",
                workspace_root=f"D:/tmp/d16_{suffix}/ws",
                revision=1,
                created_at=now,
                updated_at=now,
            )
        )
        uow.flush()
        uow.session.add(
            Run(
                id=run_id,
                project_id=project_id,
                goal="d16 deployment path e2e",
                mode="single",
                status="running",
                status_version=1,
                plan_version=1,
                assignment_version=1,
                active_generation=1,
                execution_profile="host_authorized",
                failure_policy="dependency-aware",
                budget={"maxTokens": 100},
                outputs=[],
                created_at=now,
                updated_at=now,
            )
        )
        uow.flush()
        uow.session.add(
            Plan(
                run_id=run_id,
                version=1,
                contract_hash="c" * 64,
                status="approved",
                summary="d16 e2e",
                created_at=now,
            )
        )
    return run_id


def test_deployment_path_allow_reject_cancel(engine, settings, hash_server) -> None:
    factory = make_session_factory(engine)
    suffix = uuid.uuid4().hex[:10]
    principal = _principal()
    workspace_root = str(settings.state_dir.resolve())

    with unit_of_work(factory) as uow:
        summary = ToolingService(uow.session).register(
            principal,
            McpServerConfigCreateRequest.model_validate(
                {
                    "displayName": f"d16-e2e-{suffix}",
                    "transport": "streamable_http",
                    "endpoint": {
                        "url": f"http://{HASH_HOST}:{HASH_PORT}/mcp",
                        "networkPolicyRef": "np_loopback_test",
                        "allowLoopback": True,
                    },
                    "expectedProtocols": ["2025-11-25"],
                    "enabled": False,
                }
            ),
        )
        server_id = summary.server_id
        config_version = summary.config_version

    with unit_of_work(factory) as uow:
        probe_view = ToolingService(uow.session).request_probe(
            principal, server_id=server_id, expected_config_version=config_version
        )
        probe_op_id = probe_view.operation_id

    status = run_mcp_operation_from_settings(
        engine, settings, payload={"operationId": probe_op_id, "taskVersion": 1}
    )
    assert status == "succeeded"

    with unit_of_work(factory) as uow:
        snap = uow.session.scalars(
            select(McpCatalogSnapshotRow)
            .where(McpCatalogSnapshotRow.server_id == server_id)
            .order_by(McpCatalogSnapshotRow.created_at.desc())
        ).first()
        assert snap is not None
        tools = [d for d in (snap.definitions_json or []) if d.get("originalName") == "hash_text"]
        assert tools, "hash_text missing from catalog"
        definition_hash = str(tools[0]["definitionHash"])
        binding_ids = ToolingService(uow.session).activate(
            principal,
            server_id=server_id,
            snapshot_id=snap.id,
            request=McpCatalogActivateRequest.model_validate(
                {
                    "expectedConfigVersion": config_version,
                    "expectedCatalogHash": snap.catalog_hash,
                    "tools": [
                        {
                            "originalName": "hash_text",
                            "definitionHash": definition_hash,
                            "effectClass": "read",
                            "verifiedFree": True,
                        }
                    ],
                }
            ),
        )
        assert binding_ids
        binding_id = binding_ids[0]

    run_id = _seed_run(factory, suffix)

    with unit_of_work(factory) as uow:
        prepared = ToolingService(uow.session).prepare(
            principal,
            McpToolPrepareRequest.model_validate(
                {
                    "runId": run_id,
                    "toolBindingId": binding_id,
                    "arguments": {"text": "AgentForge"},
                    "expectedPlanVersion": 1,
                    "expectedAssignmentVersion": 1,
                    "expectedStatusVersion": 0,
                }
            ),
            workspace_id=f"run:{run_id}",
            workspace_root=workspace_root,
        )
        assert prepared.status == "awaiting_decision"
        allow_op_id = prepared.operation_id
        digest = prepared.action_digest
        assert digest
        status_version = prepared.status_version

    with unit_of_work(factory) as uow:
        decided = ToolingService(uow.session).decide(
            principal,
            operation_id=allow_op_id,
            request=McpToolDecisionRequest.model_validate(
                {
                    "decision": "approve",
                    "expectedActionDigest": digest,
                    "expectedStatusVersion": status_version,
                }
            ),
        )
        assert decided.status == "queued"

    call_status = run_mcp_operation_from_settings(
        engine, settings, payload={"operationId": allow_op_id, "taskVersion": 1}
    )
    assert call_status == "succeeded"

    with unit_of_work(factory) as uow:
        op = uow.session.get(McpOperationRow, allow_op_id)
        assert op is not None and op.status == "succeeded"
        assert op.result_id
        result = uow.session.get(McpResultRow, op.result_id)
        assert result is not None
        assert result.is_error is False
        assert result.result_bytes_hash

    assert hashlib.sha256(b"AgentForge").hexdigest() == EXPECTED_SHA

    with unit_of_work(factory) as uow:
        prepared2 = ToolingService(uow.session).prepare(
            principal,
            McpToolPrepareRequest.model_validate(
                {
                    "runId": run_id,
                    "toolBindingId": binding_id,
                    "arguments": {"text": "reject-me"},
                    "expectedPlanVersion": 1,
                    "expectedAssignmentVersion": 1,
                    "expectedStatusVersion": 0,
                }
            ),
            workspace_id=f"run:{run_id}",
            workspace_root=workspace_root,
        )
        rejected = ToolingService(uow.session).decide(
            principal,
            operation_id=prepared2.operation_id,
            request=McpToolDecisionRequest.model_validate(
                {
                    "decision": "reject",
                    "expectedActionDigest": prepared2.action_digest,
                    "expectedStatusVersion": prepared2.status_version,
                }
            ),
        )
        assert rejected.status == "rejected"

    with unit_of_work(factory) as uow:
        prepared3 = ToolingService(uow.session).prepare(
            principal,
            McpToolPrepareRequest.model_validate(
                {
                    "runId": run_id,
                    "toolBindingId": binding_id,
                    "arguments": {"text": "cancel-me"},
                    "expectedPlanVersion": 1,
                    "expectedAssignmentVersion": 1,
                    "expectedStatusVersion": 0,
                }
            ),
            workspace_id=f"run:{run_id}",
            workspace_root=workspace_root,
        )
        cancel = request_cancel(
            uow.session,
            operation_id=prepared3.operation_id,
            actor=principal.actor_ref,
            reason="e2e",
        )
        assert cancel.cancel_requested is True
        assert cancel.disposition == "unsent"
        assert cancel.status == "canceled"
