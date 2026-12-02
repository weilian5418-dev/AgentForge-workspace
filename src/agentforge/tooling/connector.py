"""Trusted MCP connector entry — verifies ticket then performs probe/call."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from typing import Any

from agentforge.tooling.connections import (
    McpConnectionError,
    list_tools_bounded,
    open_client_session,
)
from agentforge.tooling.limits import DEFAULT_TOOLING_LIMITS, ToolingLimits
from agentforge.tooling.names import compute_definition_hash, validate_original_name
from agentforge.tooling.schemas import SchemaBoundError, validate_tool_schema
from agentforge.tooling.tickets import DispatchTicket, TicketError, verify_dispatch_ticket


class ConnectorError(Exception):
    def __init__(self, code: str, message: str, *, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


@dataclass(frozen=True)
class ProbeResult:
    protocol_version: str
    catalog_hash: str
    definitions: list[dict[str, Any]]
    session_id: str | None


@dataclass(frozen=True)
class CallResult:
    is_error: bool
    structured: Any | None
    text_parts: list[str]
    result_bytes_hash: str
    structured_hash: str | None
    protocol_request_id: str | None


def _tool_to_definition(tool: Any) -> dict[str, Any]:
    name = validate_original_name(str(tool.name))
    input_schema = dict(getattr(tool, "inputSchema", None) or {})
    output_schema = getattr(tool, "outputSchema", None)
    output = dict(output_schema) if isinstance(output_schema, dict) else None
    description = getattr(tool, "description", None)
    annotations_obj = getattr(tool, "annotations", None)
    annotations: dict[str, Any] = {}
    if annotations_obj is not None:
        if hasattr(annotations_obj, "model_dump"):
            annotations = {
                k: v
                for k, v in annotations_obj.model_dump(by_alias=True, exclude_none=True).items()
                if v is not None
            }
        elif isinstance(annotations_obj, dict):
            annotations = dict(annotations_obj)
    # Drop $schema from wire schemas before local bound check (display ok; refs still banned).
    try:
        validate_tool_schema(input_schema)
        if output is not None:
            validate_tool_schema(output)
    except SchemaBoundError as exc:
        raise ConnectorError(exc.code, exc.message) from exc
    definition_hash = compute_definition_hash(
        original_name=name,
        input_schema=input_schema,
        output_schema=output,
        description=description,
        annotations=annotations,
    )
    return {
        "originalName": name,
        "displayName": name,
        "description": description,
        "inputSchema": input_schema,
        "outputSchema": output,
        "annotations": annotations,
        "definitionHash": definition_hash,
    }


def _catalog_hash(definitions: list[dict[str, Any]]) -> str:
    payload = [{"name": d["originalName"], "hash": d["definitionHash"]} for d in definitions]
    payload.sort(key=lambda x: x["name"])
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def _probe_async(
    *,
    url: str,
    auth_header: str | None,
    expected_protocols: list[str],
    limits: ToolingLimits,
) -> ProbeResult:
    async with open_client_session(
        url=url,
        auth_header=auth_header,
        limits=limits,
        expected_protocols=expected_protocols,
    ) as opened:
        tools = await list_tools_bounded(
            opened.session,
            max_tools=limits.max_tools_per_catalog,
            max_pages=limits.max_catalog_pages,
        )
        definitions = [_tool_to_definition(t) for t in tools]
        names = [d["originalName"] for d in definitions]
        if len(names) != len(set(names)):
            raise ConnectorError("tool_name_collision", "Duplicate tool names in catalog")
        return ProbeResult(
            protocol_version=opened.protocol_version,
            catalog_hash=_catalog_hash(definitions),
            definitions=definitions,
            session_id=opened.session_id,
        )


async def _call_async(
    *,
    url: str,
    auth_header: str | None,
    tool_name: str,
    arguments: dict[str, Any],
    expected_protocols: list[str],
    limits: ToolingLimits,
) -> CallResult:
    async with open_client_session(
        url=url,
        auth_header=auth_header,
        limits=limits,
        expected_protocols=expected_protocols,
    ) as opened:
        result = await opened.session.call_tool(tool_name, arguments=arguments)
        text_parts: list[str] = []
        for block in result.content or []:
            text = getattr(block, "text", None)
            if isinstance(text, str):
                text_parts.append(text)
        structured = getattr(result, "structuredContent", None)
        raw = {
            "isError": bool(getattr(result, "isError", False)),
            "text": text_parts,
            "structuredContent": structured,
        }
        encoded = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
        if len(encoded) > limits.max_operation_result_bytes:
            raise ConnectorError("result_too_large", "Tool result exceeds byte limit")
        structured_hash = None
        if structured is not None:
            structured_hash = hashlib.sha256(
                json.dumps(
                    structured, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
            ).hexdigest()
        return CallResult(
            is_error=bool(getattr(result, "isError", False)),
            structured=structured,
            text_parts=text_parts,
            result_bytes_hash=hashlib.sha256(encoded).hexdigest(),
            structured_hash=structured_hash,
            protocol_request_id=None,
        )


def run_connector_job(
    *,
    ticket_token: str,
    signing_key: str,
    arguments: dict[str, Any] | None = None,
    auth_header: str | None = None,
    expected_protocols: list[str] | None = None,
    limits: ToolingLimits | None = None,
) -> ProbeResult | CallResult:
    """Sync entry used by the control worker. Verifies ticket before any network I/O."""
    caps = limits or DEFAULT_TOOLING_LIMITS
    try:
        ticket = verify_dispatch_ticket(ticket_token, signing_key=signing_key)
    except TicketError as exc:
        raise ConnectorError(exc.code, exc.message) from exc
    return asyncio.run(
        execute_verified_ticket(
            ticket=ticket,
            arguments=arguments,
            auth_header=auth_header,
            expected_protocols=expected_protocols or ["2025-11-25"],
            limits=caps,
        )
    )


async def execute_verified_ticket(
    *,
    ticket: DispatchTicket,
    arguments: dict[str, Any] | None,
    auth_header: str | None,
    expected_protocols: list[str],
    limits: ToolingLimits,
) -> ProbeResult | CallResult:
    if not ticket.endpoint_url:
        raise ConnectorError("endpoint_missing", "Ticket missing endpoint URL")
    try:
        if ticket.kind == "probe":
            return await _probe_async(
                url=ticket.endpoint_url,
                auth_header=auth_header,
                expected_protocols=expected_protocols,
                limits=limits,
            )
        if ticket.kind == "call":
            if not ticket.tool_name:
                raise ConnectorError("tool_missing", "Call ticket missing tool name")
            return await _call_async(
                url=ticket.endpoint_url,
                auth_header=auth_header,
                tool_name=ticket.tool_name,
                arguments=dict(arguments or {}),
                expected_protocols=expected_protocols,
                limits=limits,
            )
        raise ConnectorError("kind_unsupported", f"Operation kind {ticket.kind} not supported")
    except McpConnectionError as exc:
        raise ConnectorError(exc.code, exc.message) from exc
