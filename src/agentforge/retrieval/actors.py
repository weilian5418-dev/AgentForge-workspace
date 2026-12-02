"""Resolve retrieval actors from server-trusted bindings (D14-03)."""

from __future__ import annotations

from typing import Any

from agentforge.contracts.retrieval import ActorKind, RetrievalActor


class RetrievalActorError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def resolve_actor(
    *,
    actor_kind: ActorKind,
    principal_id: str,
    project_id: str,
    run_id: str | None = None,
    instance_id: str | None = None,
    session_id: str | None = None,
    attempt_id: str | None = None,
    plan_version: int | None = None,
    assignment_version: int | None = None,
    execution_generation: int | None = None,
    work_package_id: str | None = None,
    grant_version: int | None = None,
    # Callers must never trust client-supplied isTrusted / actorId alone.
    binding: dict[str, Any] | None = None,
) -> RetrievalActor:
    _ = binding
    if not principal_id or not project_id:
        raise RetrievalActorError("actor_incomplete", "principalId and projectId are required")
    if actor_kind == "user" and instance_id is not None and attempt_id is None:
        raise RetrievalActorError(
            "actor_spoof_refused",
            "user actors cannot borrow an instance without a bound attempt",
        )
    try:
        return RetrievalActor(
            actor_kind=actor_kind,
            principal_id=principal_id,
            project_id=project_id,
            run_id=run_id,
            instance_id=instance_id,
            session_id=session_id,
            attempt_id=attempt_id,
            plan_version=plan_version,
            assignment_version=assignment_version,
            execution_generation=execution_generation,
            work_package_id=work_package_id,
            grant_version=grant_version,
        )
    except Exception as exc:  # noqa: BLE001
        raise RetrievalActorError("actor_invalid", str(exc)) from exc
