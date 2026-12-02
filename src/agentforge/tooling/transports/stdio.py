"""Registered-profile stdio transport — no arbitrary subprocess fallback."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any

from agentforge.tooling.execution_profiles import (
    ExecutionProfileError,
    StdioExecutionProfile,
    validate_execution_profile,
)
from agentforge.tooling.tickets import DispatchTicket, TicketError, verify_dispatch_ticket


class StdioTransportError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class OwnedProcess:
    """Handle for a connector-owned stdio child. PID alone is not ownership proof."""

    profile_id: str
    profile_version: int
    pid: int
    epoch: int
    security_domain: str
    job_handle: Any | None = None


def launch_registered_stdio(
    *,
    profile_ref: str,
    profile_version: int,
    ticket_token: str,
    signing_key: str,
    security_domain: str,
    epoch: int = 1,
) -> OwnedProcess:
    """Launch only after ticket + profile validation.

    Without a fully_sandboxed registered profile this raises UNAVAILABLE — never
    falls back to bare subprocess.Popen for MCP stdio.
    """
    try:
        ticket = verify_dispatch_ticket(ticket_token, signing_key=signing_key)
    except TicketError as exc:
        raise StdioTransportError(exc.code, exc.message) from exc
    if ticket.kind not in {"probe", "call"}:
        raise StdioTransportError("kind_unsupported", f"Unsupported kind {ticket.kind}")
    try:
        profile = validate_execution_profile(
            profile_ref=profile_ref,
            profile_version=profile_version,
        )
    except ExecutionProfileError as exc:
        raise StdioTransportError(exc.code, exc.message) from exc
    # Reachable only when a verified sandbox profile exists.
    return _spawn_under_profile(
        profile, ticket=ticket, security_domain=security_domain, epoch=epoch
    )


def _spawn_under_profile(
    profile: StdioExecutionProfile,
    *,
    ticket: DispatchTicket,
    security_domain: str,
    epoch: int,
) -> OwnedProcess:
    _ = ticket
    # Placeholder for verified backend wiring (Job Object + restricted token + pipes).
    # Intentionally not implemented: launching without evidence would violate D16-05.
    raise StdioTransportError(
        "EXECUTION_PROFILE_UNAVAILABLE",
        f"Verified spawn backend not wired for profile={profile.profile_id} "
        f"on {sys.platform}; refusing unsafe subprocess fallback",
    )


def verify_child_environment(owned: OwnedProcess, *, expected_domain: str) -> None:
    if owned.security_domain != expected_domain:
        raise StdioTransportError(
            "security_domain_mismatch",
            "Child security domain does not match lease",
        )
    if owned.pid <= 0:
        raise StdioTransportError("invalid_pid", "Owned process has invalid pid")
    # PID liveness checks alone never prove ownership — epoch/domain required.
    if owned.epoch < 0:
        raise StdioTransportError("invalid_epoch", "Owned process epoch invalid")


def terminate_owned_process_tree(
    owned: OwnedProcess, *, grace_seconds: float = 2.0
) -> dict[str, Any]:
    """Terminate only connector-owned trees; refuse bare PID kills."""
    _ = grace_seconds
    if owned.pid <= 0 or not owned.security_domain or owned.epoch < 0:
        raise StdioTransportError(
            "ownership_unproven",
            "Refusing terminate without profile/domain/epoch ownership proof",
        )
    if owned.job_handle is None:
        # Without a job/cgroup handle we cannot prove tree membership — PID-only forbidden.
        raise StdioTransportError(
            "ownership_unproven",
            "Terminate requires job_handle/cgroup ownership proof; PID-only kill is forbidden",
        )
    # No live process exists until spawn backend is wired.
    return {
        "pid": owned.pid,
        "terminated": False,
        "reason": "no_live_process",
        "profileId": owned.profile_id,
    }


def _has_sandboxed_profile(platform: str) -> bool:
    from agentforge.tooling.execution_profiles import REGISTERED_STDIO_PROFILES

    return any(
        p.fully_sandboxed and platform in p.platforms for p in REGISTERED_STDIO_PROFILES.values()
    )


def stdio_support_matrix(*, platform: str | None = None) -> dict[str, str]:
    plat = platform or sys.platform
    if not _has_sandboxed_profile(plat):
        return {
            "transport": "stdio",
            "status": "unsupported",
            "detail": "No fully_sandboxed execution profile registered for this platform",
        }
    return {
        "transport": "stdio",
        "status": "partial",
        "detail": "Profile registered but spawn backend not wired",
    }


def scrub_inherited_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Minimal env for a future sandboxed child — strips control-plane secrets."""
    src = dict(base or {})
    denied_prefixes = ("AGENTFORGE_", "OPENAI_", "ANTHROPIC_", "AWS_", "AZURE_")
    cleaned = {
        k: v
        for k, v in src.items()
        if not any(k.startswith(p) for p in denied_prefixes)
        and k.upper() not in {"DATABASE_URL", "PGPASSWORD", "API_TOKEN"}
    }
    # Never inherit full user profile by default on Windows.
    for key in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        cleaned.pop(key, None)
    cleaned["PATH"] = ""
    cleaned["MCP_STDIO"] = "1"
    return cleaned


def current_process_env_is_unsafe_for_mcp_child() -> bool:
    """SDK stdio_client default env includes HOME/USERPROFILE — must not be used as-is."""
    return bool(
        os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.environ.get("APPDATA")
    )
