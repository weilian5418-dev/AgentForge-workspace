"""Bounded Streamable HTTP client setup — no env proxy, no redirects."""

from __future__ import annotations

from typing import Any

import httpx

from agentforge.tooling.contracts import RegisteredEndpoint
from agentforge.tooling.limits import DEFAULT_TOOLING_LIMITS, ToolingLimits
from agentforge.tooling.network import McpNetworkError, validate_registered_endpoint


def build_httpx_client(
    *,
    limits: ToolingLimits | None = None,
    headers: dict[str, str] | None = None,
    timeout_seconds: float | None = None,
) -> httpx.AsyncClient:
    """Create an egress client suitable for MCP Streamable HTTP.

    trust_env=False and follow_redirects=False are mandatory. Callers must not
    pass Authorization derived from platform API bearer.
    """
    caps = limits or DEFAULT_TOOLING_LIMITS
    timeout = timeout_seconds if timeout_seconds is not None else float(caps.connect_seconds)
    # Strip hop-by-hop / cookie inheritance; only explicit MCP headers allowed.
    safe_headers = {
        k: v for k, v in (headers or {}).items() if k.lower() not in {"cookie", "cookie2"}
    }
    # Streamable HTTP needs concurrent POST + SSE GET on the same client.
    # default_connect_concurrency caps *logical* MCP connects, not httpx sockets.
    return httpx.AsyncClient(
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(timeout, connect=float(caps.connect_seconds)),
        headers=safe_headers,
        limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
    )


def assert_http_endpoint_allowed(
    url: str,
    *,
    network_policy_ref: str,
    network_class: str,
    allow_loopback: bool,
) -> RegisteredEndpoint:
    endpoint = RegisteredEndpoint(
        url=url,
        transport="streamable_http",
        network_policy_ref=network_policy_ref,
        allow_loopback=allow_loopback,
    )
    validate_registered_endpoint(endpoint, network_class=network_class, resolve_dns=False)
    return endpoint


def redact_http_error(exc: BaseException) -> dict[str, Any]:
    """Safe error summary — never include Authorization or secret bodies."""
    if isinstance(exc, McpNetworkError):
        return {"code": exc.code, "message": exc.message}
    if isinstance(exc, httpx.HTTPStatusError):
        return {
            "code": "http_status_error",
            "message": f"HTTP {exc.response.status_code}",
            "status": exc.response.status_code,
        }
    if isinstance(exc, httpx.RequestError):
        return {"code": "http_request_error", "message": type(exc).__name__}
    return {"code": "http_error", "message": type(exc).__name__}
