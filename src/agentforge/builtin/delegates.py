"""Sub-agent delegation — first release depth=0 (D17-18).

Internal child graphs are not independent D10 reviewers or external T0 products.
"""

from __future__ import annotations

from typing import Any

from agentforge.builtin.limits import ExecutionLimits

DEFAULT_MAX_DEPTH = 0
DEFAULT_MAX_CHILDREN = 0
DEFAULT_MAX_CONCURRENT_CHILDREN = 0


class DelegationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def delegation_policy() -> dict[str, Any]:
    return {
        "enabled": False,
        "maxDepth": DEFAULT_MAX_DEPTH,
        "maxChildren": DEFAULT_MAX_CHILDREN,
        "maxConcurrentChildren": DEFAULT_MAX_CONCURRENT_CHILDREN,
        "status": "unsupported",
        "detail": "spawn/task tools are not registered; implicit general-purpose children forbidden",
    }


def authorize_delegate(
    *,
    parent_depth: int = 0,
    requested_kind: str = "task",
    limits: ExecutionLimits | None = None,
) -> None:
    _ = limits
    if parent_depth >= DEFAULT_MAX_DEPTH or DEFAULT_MAX_DEPTH == 0:
        raise DelegationError(
            "DELEGATION_DISABLED",
            f"delegate kind={requested_kind} refused: maxDepth={DEFAULT_MAX_DEPTH}",
        )
    raise DelegationError("DELEGATION_DISABLED", "delegation not enabled in this release")


def allocate_child_budget(*_args: Any, **_kwargs: Any) -> None:
    raise DelegationError(
        "DELEGATION_DISABLED",
        "child budgets are not allocated while maxChildren=0",
    )


def register_child_execution(*_args: Any, **_kwargs: Any) -> None:
    raise DelegationError(
        "DELEGATION_DISABLED",
        "child executions are not registered while delegation is disabled",
    )


def stop_descendants(*, session_id: str) -> dict[str, Any]:
    """No registered children → empty stop set is evidenced, not a hard-coded lie."""
    return {
        "sessionId": session_id,
        "registeredCount": 0,
        "stoppedCount": 0,
        "unknownCount": 0,
        "complete": True,
        "detail": "delegation_disabled_no_child_registry",
    }


def reject_spawn_tool(tool_name: str) -> dict[str, Any]:
    return {
        "status": "denied",
        "reason": "DELEGATION_DISABLED",
        "toolName": tool_name,
        "detail": "task/spawn_agent tools are not part of builtin-restricted-v1",
    }
