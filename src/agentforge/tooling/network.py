"""MCP-specific endpoint / connection-target policy (no live egress in Group A)."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import socket
from urllib.parse import urlparse

from agentforge.models.network import NetworkPolicyError, classify_endpoint, classify_ip
from agentforge.tooling.contracts import RegisteredEndpoint

# Link-local / metadata / cloud identity ranges that must never be MCP targets.
_BLOCKED_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("169.254.169.254/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("::/128"),
)


class McpNetworkError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _raise_from_network_policy(exc: NetworkPolicyError) -> None:
    raise McpNetworkError(exc.code, exc.message) from exc


def network_policy_hash(
    *,
    network_class: str,
    allow_redirects: bool,
    allow_loopback: bool,
    proxy_url: str | None,
) -> str:
    payload = {
        "allowLoopback": allow_loopback,
        "allowRedirects": allow_redirects,
        "networkClass": network_class,
        "proxyUrl": proxy_url or "",
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _reject_blocked_ip(ip_text: str) -> None:
    addr = ipaddress.ip_address(ip_text)
    for net in _BLOCKED_NETWORKS:
        if addr in net:
            raise McpNetworkError(
                "blocked_address",
                f"Target address {ip_text} is not allowed for MCP",
            )


def validate_registered_endpoint(
    endpoint: RegisteredEndpoint,
    *,
    network_class: str,
    resolve_dns: bool = False,
) -> None:
    """Validate a registered Streamable HTTP URL against MCP network policy.

    Group A performs structural + classification checks. Actual connect-time
    DNS pinning / egress gateway enforcement belongs to the connector transport.
    """
    if endpoint.transport != "streamable_http":
        raise McpNetworkError("invalid_transport", "HTTP validation requires streamable_http")
    parsed = urlparse(endpoint.url)
    if parsed.scheme not in {"http", "https"}:
        raise McpNetworkError("invalid_scheme", "Only http(s) MCP endpoints are allowed")
    if parsed.username or parsed.password:
        raise McpNetworkError("credentials_in_url", "URL userinfo is not allowed")
    if parsed.fragment:
        raise McpNetworkError("url_fragment_forbidden", "URL fragment is not allowed")
    host = (parsed.hostname or "").lower()
    if not host:
        raise McpNetworkError("invalid_host", "URL must include a hostname")

    try:
        # Literal IP in hostname — check blocked ranges immediately.
        _reject_blocked_ip(host)
    except ValueError:
        pass

    try:
        actual = classify_endpoint(endpoint.url, resolve_dns=resolve_dns)
    except NetworkPolicyError as exc:
        _raise_from_network_policy(exc)
        return

    if actual == "local":
        if not endpoint.allow_loopback or network_class != "local":
            raise McpNetworkError(
                "loopback_forbidden",
                "Loopback MCP endpoints require explicit local policy",
            )
        if parsed.scheme not in {"http", "https"}:
            raise McpNetworkError("invalid_scheme", "Loopback scheme invalid")
    elif actual == "private":
        if network_class not in {"private", "local"}:
            raise McpNetworkError(
                "private_forbidden",
                "Private MCP endpoints require private network policy",
            )
    else:
        if network_class != "remote":
            raise McpNetworkError(
                "remote_forbidden",
                "Remote MCP endpoints require remote network policy",
            )
        if parsed.scheme != "https":
            raise McpNetworkError("https_required", "Remote MCP endpoints require HTTPS")

    # First-version policy: no redirects, no inherited proxy env (enforced at transport).
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise McpNetworkError("dns_resolution_failed", f"Cannot resolve host {host}") from exc
        for info in infos:
            ip = str(info[4][0])
            _reject_blocked_ip(ip)
            classify_ip(ip)


def bind_actual_connection_target(
    *,
    registered_url: str,
    resolved_ip: str,
    network_class: str,
    allow_loopback: bool,
) -> str:
    """Bind a connect-time IP to the registered URL host policy.

    Does not open sockets; used by the connector after DNS resolution.
    """
    _reject_blocked_ip(resolved_ip)
    ip_class = classify_ip(resolved_ip)
    if ip_class == "local" and not allow_loopback:
        raise McpNetworkError("loopback_forbidden", "Resolved loopback not authorized")
    if network_class == "remote" and ip_class != "remote":
        raise McpNetworkError(
            "dns_rebinding_risk",
            "Resolved address class does not match remote policy",
        )
    if network_class == "private" and ip_class == "remote":
        raise McpNetworkError(
            "network_class_mismatch",
            "Private policy cannot bind a remote address",
        )
    parsed = urlparse(registered_url)
    if not parsed.hostname:
        raise McpNetworkError("invalid_host", "Registered URL missing host")
    return f"{parsed.scheme}://{parsed.hostname}:{parsed.port or (443 if parsed.scheme == 'https' else 80)}{parsed.path or ''}"
