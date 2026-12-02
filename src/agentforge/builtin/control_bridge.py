"""Trusted control-side bridge injected into BuiltinAgentAdapter (D17-06)."""

from __future__ import annotations

from typing import Any, Protocol

from sqlalchemy.orm import Session

from agentforge.builtin.repository import BuiltinRepository
from agentforge.core.config import Settings


class BuiltinControlBridge(Protocol):
    """Minimal surface the adapter may call — no provider keys, no free DML."""

    def create_session(
        self, *, profile_id: str, workspace_id: str, operation_id: str, context: dict[str, Any]
    ) -> dict[str, Any]: ...

    def submit_task(self, *, session_ref: str, payload: dict[str, Any]) -> dict[str, Any]: ...

    def deliver_message(self, *, session_ref: str, message: dict[str, Any]) -> dict[str, Any]: ...

    def poll_events(
        self, *, session_ref: str, cursor: str | None = None
    ) -> list[dict[str, Any]]: ...

    def respond_approval(
        self,
        *,
        session_ref: str,
        request_id: str,
        decision: str,
        semantic: str | None = None,
    ) -> dict[str, Any]: ...

    def request_stop(self, *, session_ref: str, operation_id: str) -> dict[str, Any]: ...

    def inspect_execution(self, *, session_ref: str) -> dict[str, Any]: ...

    def resume_or_handoff(self, *, session_ref: str, context: dict[str, Any]) -> dict[str, Any]: ...

    def close_session(self, *, session_ref: str) -> dict[str, Any]: ...


class SessionBuiltinControlBridge:
    """In-process bridge bound to a SQLAlchemy Session (control worker only)."""

    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or Settings()
        self.repo = BuiltinRepository(session)

    def create_session(
        self, *, profile_id: str, workspace_id: str, operation_id: str, context: dict[str, Any]
    ) -> dict[str, Any]:
        instance_id = str(context.get("instanceId") or context.get("instance_id") or "")
        environment_id = str(
            context.get("environmentId") or context.get("environment_id") or "platform"
        )
        if not instance_id:
            return {"status": "failed", "detail": "create_session requires trusted instanceId"}
        view = self.repo.create_bound_session(
            instance_id=instance_id,
            workspace_id=workspace_id,
            environment_id=environment_id,
            profile_id=profile_id,
            profile_config_version=int(context.get("profileConfigVersion") or 1),
            operation_id=operation_id,
            native_session_id=str(context.get("nativeSessionId") or "") or None,
            instance_attempt_id=str(context.get("attemptId") or context.get("attempt_id") or "")
            or None,
            run_id=str(context.get("runId") or context.get("run_id") or "") or None,
            plan_version=_int_or_none(context.get("planVersion") or context.get("plan_version")),
            assignment_version=_int_or_none(
                context.get("assignmentVersion") or context.get("assignment_version")
            ),
            execution_generation=int(
                context.get("executionGeneration") or context.get("generation") or 1
            ),
        )
        return {
            "status": "succeeded",
            "sessionRef": view.session_ref,
            "sessionId": view.session_id,
            "receiptRef": f"bcreate_{operation_id}",
            "detail": "builtin_session_bound",
        }

    def submit_task(self, *, session_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        from agentforge.builtin.inbox import enqueue_received_task

        return enqueue_received_task(self.repo, session_ref=session_ref, payload=payload)

    def deliver_message(self, *, session_ref: str, message: dict[str, Any]) -> dict[str, Any]:
        from agentforge.builtin.inbox import enqueue_received_message

        return enqueue_received_message(self.repo, session_ref=session_ref, message=message)

    def poll_events(self, *, session_ref: str, cursor: str | None = None) -> list[dict[str, Any]]:
        from agentforge.builtin.events import poll_session_events

        return poll_session_events(self.repo, session_ref=session_ref, cursor=cursor)

    def respond_approval(
        self,
        *,
        session_ref: str,
        request_id: str,
        decision: str,
        semantic: str | None = None,
    ) -> dict[str, Any]:
        from agentforge.builtin.authorization import resolve_matching_decision

        return resolve_matching_decision(
            self.session,
            session_ref=session_ref,
            request_id=request_id,
            decision=decision,
            semantic=semantic,
        )

    def request_stop(self, *, session_ref: str, operation_id: str) -> dict[str, Any]:
        from agentforge.builtin.stop_coordinator import request_builtin_stop

        view = self.repo.get_current_session(session_ref=session_ref)
        if view is None:
            return {"status": "failed", "detail": "unknown sessionRef"}
        out = request_builtin_stop(
            self.session, session_id=view.session_id, operation_id=operation_id
        )
        return {**out, "sessionRef": session_ref}

    def inspect_execution(self, *, session_ref: str) -> dict[str, Any]:
        from agentforge.builtin.inspection import inspect_builtin_execution

        return inspect_builtin_execution(self.repo, session_ref=session_ref)

    def resume_or_handoff(self, *, session_ref: str, context: dict[str, Any]) -> dict[str, Any]:
        from agentforge.builtin.recovery import handoff_to_new_attempt, resume_bound_session

        new_attempt = context.get("newAttemptId") or context.get("attemptId")
        new_gen = context.get("executionGeneration") or context.get("generation")
        if new_attempt and new_gen is not None:
            return handoff_to_new_attempt(
                self.session,
                session_ref=session_ref,
                new_attempt_id=str(new_attempt),
                new_generation=int(new_gen),
            )
        return resume_bound_session(self.session, session_ref=session_ref)

    def close_session(self, *, session_ref: str) -> dict[str, Any]:
        from agentforge.builtin.recovery import close_session as close_bound

        return close_bound(self.session, session_ref=session_ref)


def _int_or_none(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, (str, bytes, bytearray)):
        try:
            return int(value)
        except ValueError:
            return None
    return None
