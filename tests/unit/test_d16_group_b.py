"""D16 Group B: tickets, callbacks, budget, connector against real FastMCP HTTP."""

from __future__ import annotations

import hashlib
import threading
import time
from typing import Any

import pytest

from agentforge.models.budget import BudgetError
from agentforge.tooling.budget import quote_tool_usage, reserve_for_subject
from agentforge.tooling.callbacks import (
    CallbackPolicyError,
    NotificationBudget,
    handle_list_changed,
    handle_server_request,
    record_progress,
)
from agentforge.tooling.connector import CallResult, ConnectorError, ProbeResult, run_connector_job
from agentforge.tooling.tickets import (
    DispatchTicket,
    TicketError,
    sign_dispatch_ticket,
    verify_dispatch_ticket,
)

SIGNING_KEY = "k" * 32


def test_dispatch_ticket_roundtrip_and_tamper() -> None:
    ticket = DispatchTicket(
        operation_id="mcpop_1",
        attempt_id="mcpattempt_1",
        dispatch_id="mcpdisp_1",
        kind="probe",
        server_id="mcpsrv_1",
        config_version=1,
        endpoint_url="http://127.0.0.1:18761/mcp",
        expires_at_unix=int(time.time()) + 60,
    )
    token = sign_dispatch_ticket(ticket, signing_key=SIGNING_KEY)
    restored = verify_dispatch_ticket(token, signing_key=SIGNING_KEY)
    assert restored.operation_id == "mcpop_1"
    bad = token[:-4] + "dead"
    with pytest.raises(TicketError, match="signature|malformed|invalid"):
        verify_dispatch_ticket(bad, signing_key=SIGNING_KEY)


def test_callbacks_reject_sampling_and_bound_progress() -> None:
    with pytest.raises(CallbackPolicyError, match="not supported"):
        handle_server_request("sampling/createMessage", {})
    budget = NotificationBudget(max_count=3, max_total_bytes=100)
    handle_list_changed(budget)
    assert budget.list_changed is True
    record_progress(budget, payload_bytes=10)
    record_progress(budget, payload_bytes=10)
    with pytest.raises(CallbackPolicyError):
        record_progress(budget, payload_bytes=10)


def test_verified_free_budget_skips_reserve() -> None:
    quote = quote_tool_usage(verified_free=True, max_cost=None, currency=None)
    assert reserve_for_subject(None, account_id=None, subject_id="mcpop_1", quote=quote) is None
    with pytest.raises(BudgetError, match="HARD_COST|Unknown"):
        quote_tool_usage(verified_free=False, max_cost=None, currency="USD")


def _start_hash_server(port: int) -> tuple[Any, threading.Thread]:
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("review-hash-service")

    @server.tool(name="hash_text", description="hash")
    def hash_text(text: str) -> dict[str, int | str]:
        raw = text.encode("utf-8")
        return {"byteLength": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}

    server.settings.host = "127.0.0.1"
    server.settings.port = port
    server.settings.streamable_http_path = "/mcp"
    thread = threading.Thread(
        target=lambda: server.run(transport="streamable-http"),
        name="d16-hash-server",
        daemon=True,
    )
    thread.start()
    # Wait until port accepts connections
    import socket

    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)
    else:
        pytest.fail("FastMCP sample server did not start")
    return server, thread


@pytest.fixture(scope="module")
def hash_server_url() -> str:
    port = 18762  # avoid clashing with manual sample on 18761
    _start_hash_server(port)
    return f"http://127.0.0.1:{port}/mcp"


def test_connector_probe_and_call_real_http(hash_server_url: str) -> None:
    probe_ticket = DispatchTicket(
        operation_id="mcpop_probe",
        attempt_id="mcpattempt_probe",
        dispatch_id="mcpdisp_probe",
        kind="probe",
        server_id="mcpsrv_test",
        config_version=1,
        endpoint_url=hash_server_url,
        expires_at_unix=int(time.time()) + 120,
    )
    probe_token = sign_dispatch_ticket(probe_ticket, signing_key=SIGNING_KEY)
    probe = run_connector_job(ticket_token=probe_token, signing_key=SIGNING_KEY)
    assert isinstance(probe, ProbeResult)
    assert any(d["originalName"] == "hash_text" for d in probe.definitions)
    assert len(probe.catalog_hash) == 64

    call_ticket = DispatchTicket(
        operation_id="mcpop_call",
        attempt_id="mcpattempt_call",
        dispatch_id="mcpdisp_call",
        kind="call",
        server_id="mcpsrv_test",
        config_version=1,
        endpoint_url=hash_server_url,
        tool_name="hash_text",
        expires_at_unix=int(time.time()) + 120,
    )
    call_token = sign_dispatch_ticket(call_ticket, signing_key=SIGNING_KEY)
    result = run_connector_job(
        ticket_token=call_token,
        signing_key=SIGNING_KEY,
        arguments={"text": "AgentForge"},
    )
    assert isinstance(result, CallResult)
    assert result.is_error is False
    expected = hashlib.sha256(b"AgentForge").hexdigest()
    assert result.structured is not None
    assert result.structured.get("sha256") == expected
    assert result.structured.get("byteLength") == 10


def test_connector_rejects_expired_ticket(hash_server_url: str) -> None:
    ticket = DispatchTicket(
        operation_id="mcpop_x",
        attempt_id="mcpattempt_x",
        dispatch_id="mcpdisp_x",
        kind="probe",
        server_id="mcpsrv_test",
        config_version=1,
        endpoint_url=hash_server_url,
        expires_at_unix=int(time.time()) - 5,
    )
    token = sign_dispatch_ticket(ticket, signing_key=SIGNING_KEY)
    with pytest.raises(ConnectorError, match="expired|ticket"):
        run_connector_job(ticket_token=token, signing_key=SIGNING_KEY)
