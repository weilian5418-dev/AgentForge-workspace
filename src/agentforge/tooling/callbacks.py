"""Server→client reverse requests — default deny; notifications are bounded."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session


class CallbackPolicyError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


_UNSUPPORTED_SERVER_REQUESTS = frozenset(
    {
        "sampling/createMessage",
        "elicitation/create",
        "roots/list",
        "channels/create",
    }
)


@dataclass
class WallDeadline:
    """Fixed wall clock deadline — progress/heartbeat must not extend it."""

    deadline_monotonic: float

    @classmethod
    def from_seconds(cls, seconds: float) -> WallDeadline:
        return cls(deadline_monotonic=time.monotonic() + max(0.0, seconds))

    def remaining(self) -> float:
        return self.deadline_monotonic - time.monotonic()

    def expired(self) -> bool:
        return self.remaining() <= 0


@dataclass
class NotificationBudget:
    max_count: int = 256
    max_total_bytes: int = 256 * 1024
    count: int = 0
    total_bytes: int = 0
    list_changed: bool = False
    reasons: list[str] = field(default_factory=list)
    wall: WallDeadline | None = None

    def record(self, *, kind: str, payload_bytes: int) -> None:
        if self.wall is not None and self.wall.expired():
            raise CallbackPolicyError(
                "wall_deadline_exceeded",
                "Notification received after fixed wall deadline",
            )
        self.count += 1
        self.total_bytes += max(0, payload_bytes)
        if self.count > self.max_count:
            raise CallbackPolicyError("notification_flood", "Too many server notifications")
        if self.total_bytes > self.max_total_bytes:
            raise CallbackPolicyError("notification_too_large", "Notification byte budget exceeded")
        if kind == "notifications/tools/list_changed":
            self.list_changed = True
            self.reasons.append("list_changed")


def handle_server_request(method: str, params: dict[str, Any] | None = None) -> None:
    """Reject unsupported reverse requests. Never elevates authority."""
    _ = params
    if method in _UNSUPPORTED_SERVER_REQUESTS:
        raise CallbackPolicyError(
            "reverse_request_unsupported",
            f"Server request {method} is not supported",
        )
    raise CallbackPolicyError(
        "reverse_request_unsupported",
        f"Unknown server request {method} is not supported",
    )


def handle_list_changed(
    budget: NotificationBudget,
    *,
    session: Session | None = None,
    snapshot_id: str | None = None,
    actor: str = "mcp_connector",
) -> None:
    budget.record(kind="notifications/tools/list_changed", payload_bytes=64)
    if session is not None and snapshot_id:
        from agentforge.tooling.recovery import apply_list_changed_invalidation

        apply_list_changed_invalidation(session, snapshot_id=snapshot_id, actor=actor)


def record_progress(
    budget: NotificationBudget,
    *,
    payload_bytes: int,
    wall: WallDeadline | None = None,
) -> None:
    """Record progress without extending the wall deadline."""
    if wall is not None:
        budget.wall = wall
    elif budget.wall is None:
        # Progress alone must not create an unbounded lifetime.
        pass
    budget.record(kind="notifications/progress", payload_bytes=payload_bytes)
    # Explicitly do not mutate wall.deadline_monotonic here.
