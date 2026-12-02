"""Unit tests for WorkBuddy wbipc crypto/handshake helpers."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from agentforge.adapters.wbipc_client import (
    WbipcClient,
    load_endpoint,
    make_proof,
    probe_wbipc_available,
    ticket_id_hex,
)


def test_ticket_id_is_hex_of_sha256_prefix() -> None:
    tid = ticket_id_hex("sample-ticket")
    assert len(tid) == 16
    assert all(c in "0123456789abcdef" for c in tid)


def test_make_proof_stable() -> None:
    a = make_proof(
        "ticket",
        role="client",
        protocol=1,
        endpoint=r"\\.\pipe\wbipc-test",
        client_nonce="cn",
        server_nonce="sn",
    )
    b = make_proof(
        "ticket",
        role="client",
        protocol=1,
        endpoint=r"\\.\pipe\wbipc-test",
        client_nonce="cn",
        server_nonce="sn",
    )
    assert a == b
    assert a != make_proof(
        "ticket",
        role="server",
        protocol=1,
        endpoint=r"\\.\pipe\wbipc-test",
        client_nonce="cn",
        server_nonce="sn",
    )


def test_load_endpoint_and_probe(tmp_path: Path) -> None:
    path = tmp_path / "endpoint.json"
    path.write_text(
        json.dumps({"endpoint": r"\\.\pipe\wbipc-x", "ticket": "abc"}),
        encoding="utf-8",
    )
    endpoint, ticket = load_endpoint(path)
    assert endpoint.endswith("wbipc-x")
    assert ticket == "abc"
    probe = probe_wbipc_available(path)
    assert probe["available"] is True
    assert probe["ticketPresent"] is True
    assert "abc" not in json.dumps(probe)


def test_connect_handshake_mocked() -> None:
    client = WbipcClient(endpoint=r"\\.\pipe\wbipc-x", ticket="ticket-value")
    fake_file = MagicMock()
    written: list[bytes] = []

    def write(data: bytes) -> int:
        written.append(data)
        return len(data)

    fake_file.write.side_effect = write
    client_nonce_holder: dict[str, str] = {}

    def recv_side_effect(timeout: float = 5.0) -> dict:
        _ = timeout
        if not hasattr(recv_side_effect, "n"):
            recv_side_effect.n = 0  # type: ignore[attr-defined]
        recv_side_effect.n += 1  # type: ignore[attr-defined]
        if recv_side_effect.n == 1:  # type: ignore[attr-defined]
            # Reconstruct challenge using nonce from first write.
            hello = json.loads(written[0].decode().strip())
            client_nonce_holder["n"] = hello["client_nonce"]
            return {
                "type": "session_challenge",
                "protocol": 1,
                "server_nonce": "server-nonce",
                "server_proof": make_proof(
                    "ticket-value",
                    role="server",
                    protocol=1,
                    endpoint=r"\\.\pipe\wbipc-x",
                    client_nonce=hello["client_nonce"],
                    server_nonce="server-nonce",
                ),
            }
        return {
            "type": "session_hello_ack",
            "protocol": 1,
            "connection_epoch": "ce-test",
            "max_inflight": 4,
            "methods": ["wb.request", "wb.entitlement"],
        }

    with patch("agentforge.adapters.wbipc_client._open_pipe", return_value=fake_file):
        with patch.object(client, "recv", side_effect=recv_side_effect):
            session = client.connect()
    assert session.connection_epoch == "ce-test"
    assert session.methods == ["wb.request", "wb.entitlement"]
    assert session.pipes == session.methods
    assert b"ticket-value" not in b"".join(written)
    client.close()
