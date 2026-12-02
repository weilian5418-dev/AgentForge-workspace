"""MCP client session open/initialize/close for Streamable HTTP."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Implementation, InitializeResult

from agentforge.tooling.limits import DEFAULT_TOOLING_LIMITS, ToolingLimits
from agentforge.tooling.transports.http import build_httpx_client


class McpConnectionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class OpenSession:
    session: ClientSession
    initialize_result: InitializeResult
    protocol_version: str
    session_id: str | None


@asynccontextmanager
async def open_client_session(
    *,
    url: str,
    auth_header: str | None = None,
    limits: ToolingLimits | None = None,
    expected_protocols: list[str] | None = None,
) -> AsyncIterator[OpenSession]:
    """Open a Streamable HTTP MCP session, initialize tools-only, then close."""
    caps = limits or DEFAULT_TOOLING_LIMITS
    headers: dict[str, str] = {}
    if auth_header:
        headers["Authorization"] = auth_header
    client = build_httpx_client(
        limits=caps,
        headers=headers,
        timeout_seconds=float(caps.wall_deadline_seconds),
    )
    try:
        async with client:
            async with streamable_http_client(url, http_client=client) as streams:
                read_stream, write_stream, get_session_id = streams
                async with ClientSession(read_stream, write_stream) as session:
                    init = await initialize_tools_only(session)
                    negotiated = str(init.protocolVersion)
                    allowed = set(
                        expected_protocols
                        or ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
                    )
                    if negotiated not in allowed:
                        raise McpConnectionError(
                            "protocol_unsupported",
                            f"Negotiated protocol {negotiated} not in expected set",
                        )
                    yield OpenSession(
                        session=session,
                        initialize_result=init,
                        protocol_version=negotiated,
                        session_id=get_session_id() if callable(get_session_id) else None,
                    )
    except McpConnectionError:
        raise
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {401, 403}:
            raise McpConnectionError("auth_required", f"HTTP {exc.response.status_code}") from exc
        raise McpConnectionError("http_status_error", f"HTTP {exc.response.status_code}") from exc
    except BaseExceptionGroup as exc:
        # Unwrap httpx pool / task group failures into a single coded error.
        root = exc.exceptions[0] if exc.exceptions else exc
        raise McpConnectionError("connection_failed", type(root).__name__) from exc
    except Exception as exc:
        raise McpConnectionError("connection_failed", type(exc).__name__) from exc


async def initialize_tools_only(session: ClientSession) -> InitializeResult:
    """Initialize with client identity only — do not invent unsupported capabilities."""
    result = await session.initialize()
    _ = Implementation(name="agentforge-mcp-connector", version="0.1.0")
    return result


async def list_tools_bounded(
    session: ClientSession,
    *,
    max_tools: int,
    max_pages: int,
) -> list[Any]:
    tools: list[Any] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    pages = 0
    while True:
        pages += 1
        if pages > max_pages:
            raise McpConnectionError("catalog_too_many_pages", "tools/list exceeded page budget")
        if cursor is not None:
            if cursor in seen_cursors:
                raise McpConnectionError("catalog_cursor_replay", "Duplicate tools/list cursor")
            seen_cursors.add(cursor)
        result = await session.list_tools(cursor=cursor)
        for tool in result.tools:
            tools.append(tool)
            if len(tools) > max_tools:
                raise McpConnectionError(
                    "catalog_too_many_tools", "tools/list exceeded tool budget"
                )
        cursor = result.nextCursor
        if not cursor:
            break
    return tools


async def close_connection(session: ClientSession) -> None:
    _ = session
