"""Ledger-backed binding for retrieval API (R01) — client scopes may only narrow."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.retrieval import ReadScopeSpec, RetrievalActor
from agentforge.retrieval.actors import RetrievalActorError, resolve_actor
from agentforge.retrieval.scopes import ScopeError, path_in_scopes, resolve_effective_read_scope
from agentforge.storage.models import (
    AgentInstanceRow,
    InstanceAttemptRow,
    NativeSessionRow,
    Plan,
    Project,
    RetrievalSourceRow,
    Run,
    WorkPackage,
)


class LedgerAuthError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def require_project(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise LedgerAuthError("project_not_found", f"project not found: {project_id}")
    return project


def require_run(session: Session, *, run_id: str, project_id: str) -> Run:
    run = session.get(Run, run_id)
    if run is None:
        raise LedgerAuthError("run_not_found", f"run not found: {run_id}")
    if run.project_id != project_id:
        raise LedgerAuthError("run_project_mismatch", "run does not belong to project")
    return run


def require_registered_sources(
    session: Session,
    *,
    project_id: str,
    source_ids: list[str],
) -> list[RetrievalSourceRow]:
    if not source_ids:
        raise LedgerAuthError("sources_required", "allowedSourceSnapshotIds required")
    rows: list[RetrievalSourceRow] = []
    for sid in source_ids:
        row = session.get(RetrievalSourceRow, sid)
        if row is None:
            raise LedgerAuthError("source_not_found", f"source not registered: {sid}")
        if row.project_id != project_id:
            raise LedgerAuthError("source_project_mismatch", f"source outside project: {sid}")
        rows.append(row)
    return rows


def resolve_recipient_from_ledger(
    session: Session,
    *,
    project_id: str,
    actor_kind: str,
    principal_id: str,
    run_id: str | None = None,
    instance_id: str | None = None,
    session_id: str | None = None,
    attempt_id: str | None = None,
    assignment_version: int | None = None,
    execution_generation: int | None = None,
    grant_version: int | None = None,
) -> RetrievalActor:
    """Resolve recipient only from current ledger rows — never trust client IDs alone."""
    if actor_kind == "user":
        try:
            return resolve_actor(
                actor_kind="user",
                principal_id=principal_id,
                project_id=project_id,
                run_id=run_id,
                grant_version=grant_version,
            )
        except RetrievalActorError as exc:
            raise LedgerAuthError(exc.code, exc.message) from exc

    if actor_kind != "agent":
        raise LedgerAuthError("actor_kind_unsupported", f"unsupported actorKind={actor_kind}")

    if not run_id or not instance_id or not attempt_id:
        raise LedgerAuthError(
            "recipient_incomplete",
            "agent recipient requires runId, instanceId, and attemptId",
        )
    require_run(session, run_id=run_id, project_id=project_id)

    instance = session.get(AgentInstanceRow, instance_id)
    if instance is None:
        raise LedgerAuthError("instance_not_found", f"agent instance not found: {instance_id}")
    if instance.run_id != run_id:
        raise LedgerAuthError("instance_run_mismatch", "instance does not belong to run")

    attempt = session.get(InstanceAttemptRow, attempt_id)
    if attempt is None:
        raise LedgerAuthError("attempt_not_found", f"attempt not found: {attempt_id}")
    if attempt.instance_id != instance_id or attempt.run_id != run_id:
        raise LedgerAuthError("attempt_binding_mismatch", "attempt does not match instance/run")
    terminal = {"succeeded", "failed", "cancelled", "superseded"}
    if attempt.status in terminal:
        raise LedgerAuthError("attempt_not_active", f"attempt status={attempt.status}")

    resolved_session = session_id
    if session_id is not None:
        native = session.get(NativeSessionRow, session_id)
        if native is None:
            raise LedgerAuthError("session_not_found", f"session not found: {session_id}")
        if native.instance_id != instance_id:
            raise LedgerAuthError("session_instance_mismatch", "session does not match instance")
    elif instance.native_session_id:
        resolved_session = instance.native_session_id

    resolved_assignment = assignment_version
    if resolved_assignment is None:
        resolved_assignment = instance.assignment_version
    elif (
        instance.assignment_version is not None
        and resolved_assignment != instance.assignment_version
    ):
        raise LedgerAuthError("assignment_mismatch", "assignmentVersion does not match instance")

    resolved_generation = execution_generation
    if resolved_generation is None:
        resolved_generation = (
            instance.generation if instance.generation is not None else attempt.generation
        )
    elif resolved_generation != attempt.generation and (
        instance.generation is None or resolved_generation != instance.generation
    ):
        raise LedgerAuthError("generation_mismatch", "executionGeneration does not match ledger")

    try:
        return resolve_actor(
            actor_kind="agent",
            principal_id=principal_id,
            project_id=project_id,
            run_id=run_id,
            instance_id=instance_id,
            session_id=resolved_session,
            attempt_id=attempt_id,
            assignment_version=resolved_assignment,
            execution_generation=resolved_generation,
            grant_version=grant_version,
            work_package_id=attempt.work_package_id,
        )
    except RetrievalActorError as exc:
        raise LedgerAuthError(exc.code, exc.message) from exc


def _trusted_scopes_for_run(session: Session, run_id: str) -> list[ReadScopeSpec]:
    packages = list(session.scalars(select(WorkPackage).where(WorkPackage.run_id == run_id)).all())
    specs: list[ReadScopeSpec] = []
    for wp in packages:
        for raw in wp.write_scopes or []:
            text = str(raw)
            if text.endswith("/") or text.endswith("\\"):
                specs.append(ReadScopeSpec(kind="directory", path=text))
            else:
                # Treat bare write roots without slash as directories.
                if "/" not in text and "\\" not in text:
                    specs.append(ReadScopeSpec(kind="directory", path=text + "/"))
                else:
                    specs.append(ReadScopeSpec(kind="file", path=text))
    # Also allow relative paths declared on the approved plan deliverables.
    plan_rows = list(session.scalars(select(Plan).where(Plan.run_id == run_id)).all())
    for plan in plan_rows:
        spec = plan.spec_json or {}
        for wp in spec.get("workPackages") or []:
            for path in wp.get("readScopes") or []:
                text = str(path)
                if text.endswith("/"):
                    specs.append(ReadScopeSpec(kind="directory", path=text))
                else:
                    specs.append(ReadScopeSpec(kind="file", path=text))
            for d in wp.get("deliverables") or []:
                rel = d.get("relativePath")
                if rel:
                    specs.append(ReadScopeSpec(kind="file", path=str(rel)))
    if not specs:
        raise LedgerAuthError(
            "trusted_scope_missing",
            "no ledger read/write scopes for run — cannot authorize client scopes",
        )
    return specs


def _request_within_trusted(requested: ReadScopeSpec, trusted: list[ReadScopeSpec]) -> bool:
    path = str(requested.path).rstrip("/\\")
    if path_in_scopes(path, trusted):
        return True
    # Directory request: every conceptual child under this prefix must be in trusted,
    # approximated by requiring the directory node itself to fall under a trusted directory.
    if requested.kind == "directory":
        probe = path + "/.__probe__"
        return path_in_scopes(probe, trusted) or path_in_scopes(path, trusted)
    return False


def resolve_scope_from_ledger(
    session: Session,
    *,
    actor: RetrievalActor,
    requested_scopes: list[dict[str, Any]] | list[ReadScopeSpec],
    allowed_source_snapshot_ids: list[str],
    run_id: str | None,
) -> Any:
    require_project(session, actor.project_id)
    require_registered_sources(
        session, project_id=actor.project_id, source_ids=list(allowed_source_snapshot_ids)
    )
    if not run_id and actor.run_id:
        run_id = actor.run_id
    if not run_id:
        raise LedgerAuthError(
            "run_required",
            "runId required to resolve trusted scopes from ledger",
        )
    require_run(session, run_id=run_id, project_id=actor.project_id)
    trusted = _trusted_scopes_for_run(session, run_id)

    requested: list[ReadScopeSpec] = []
    for item in requested_scopes:
        if isinstance(item, ReadScopeSpec):
            requested.append(item)
        else:
            requested.append(ReadScopeSpec.model_validate(item))
    if not requested:
        raise LedgerAuthError("scope_empty", "scopes required")

    narrowed: list[ReadScopeSpec] = []
    for spec in requested:
        if not _request_within_trusted(spec, trusted):
            raise LedgerAuthError(
                "scope_expand_refused",
                f"client scope outside trusted ledger grant: {spec.path}",
            )
        narrowed.append(spec)

    try:
        return resolve_effective_read_scope(
            actor=actor,
            work_package_scopes=narrowed,
            allowed_source_snapshot_ids=list(allowed_source_snapshot_ids),
        )
    except ScopeError as exc:
        raise LedgerAuthError(exc.code, exc.message) from exc
