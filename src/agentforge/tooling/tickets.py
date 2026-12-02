"""Short-lived dispatch tickets for connector jobs (HMAC-bound)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText


class DispatchTicket(ContractModel):
    operation_id: OpaqueId
    attempt_id: OpaqueId
    dispatch_id: OpaqueId
    kind: ShortText
    server_id: OpaqueId
    config_version: int
    task_version: int = 1
    epoch: int = 0
    expires_at_unix: int
    endpoint_url: ShortText | None = None
    tool_name: ShortText | None = None
    arguments_hash: Sha256Hex | None = None
    catalog_hash: Sha256Hex | None = None
    definition_hash: Sha256Hex | None = None


class TicketError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _canonical(ticket: DispatchTicket) -> bytes:
    payload = ticket.model_dump(by_alias=True, mode="json")
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def sign_dispatch_ticket(ticket: DispatchTicket, *, signing_key: str) -> str:
    if len(signing_key) < 32:
        raise TicketError("signing_key_weak", "Dispatch signing key must be at least 32 chars")
    digest = hmac.new(signing_key.encode("utf-8"), _canonical(ticket), hashlib.sha256).hexdigest()
    body = ticket.model_dump_json(by_alias=True)
    return f"v1.{digest}.{body}"


def verify_dispatch_ticket(
    token: str, *, signing_key: str, now: int | None = None
) -> DispatchTicket:
    if len(signing_key) < 32:
        raise TicketError("signing_key_weak", "Dispatch signing key must be at least 32 chars")
    parts = token.split(".", 2)
    if len(parts) != 3 or parts[0] != "v1":
        raise TicketError("ticket_malformed", "Dispatch ticket format invalid")
    digest, body = parts[1], parts[2]
    try:
        ticket = DispatchTicket.model_validate_json(body)
    except Exception as exc:
        raise TicketError("ticket_malformed", "Dispatch ticket payload invalid") from exc
    expected = hmac.new(signing_key.encode("utf-8"), _canonical(ticket), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(digest, expected):
        raise TicketError("ticket_invalid", "Dispatch ticket signature mismatch")
    when = int(time.time() if now is None else now)
    if ticket.expires_at_unix <= when:
        raise TicketError("ticket_expired", "Dispatch ticket expired")
    return ticket


def ticket_public_view(ticket: DispatchTicket) -> dict[str, Any]:
    return {
        "operationId": ticket.operation_id,
        "attemptId": ticket.attempt_id,
        "dispatchId": ticket.dispatch_id,
        "kind": ticket.kind,
        "expiresAtUnix": ticket.expires_at_unix,
    }
