"""Evidence read authorization — ledger + principal, never opaque id alone (D18-02)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from agentforge.contracts.evidence import EvidenceRef
from agentforge.queries.authorization import (
    AuthenticatedPrincipal,
    QueryAuthError,
    authorize_run_read,
)
from agentforge.storage.models import Project, Run


class EvidenceAuthError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def authorize_evidence_ref(
    session: Session,
    principal: AuthenticatedPrincipal,
    ref: EvidenceRef,
) -> EvidenceRef:
    if not principal.credential_id or not principal.actor_ref:
        raise EvidenceAuthError("unauthorized", "principal required")
    if "deny_all" in principal.scopes:
        raise EvidenceAuthError("forbidden", "principal cannot read evidence")
    if "deny_evidence" in principal.scopes:
        raise EvidenceAuthError("forbidden", "evidence scope denied")

    run_id = ref.run_id
    if ref.kind == "run":
        run_id = ref.id
    if run_id:
        try:
            run = authorize_run_read(session, principal, run_id)
        except QueryAuthError as exc:
            raise EvidenceAuthError(exc.code, exc.message) from exc
        if ref.project_id and ref.project_id != run.project_id:
            raise EvidenceAuthError("forbidden", "project/run mismatch")
        if ref.kind == "run":
            return EvidenceRef(
                kind="run",
                id=run.id,
                project_id=run.project_id,
                run_id=run.id,
                version=run.status_version,
            )
        return ref

    if ref.project_id:
        project = session.get(Project, ref.project_id)
        if project is None:
            raise EvidenceAuthError("not_found", ref.project_id)
        return ref

    # Content hash alone never authorizes body read.
    if ref.content_hash and not run_id and not ref.project_id:
        raise EvidenceAuthError("forbidden", "hash-only evidence refs are not readable")

    raise EvidenceAuthError("forbidden", f"cannot authorize evidence kind={ref.kind}")


def authorize_cross_project_edge(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    from_project_id: str,
    to_project_id: str,
) -> bool:
    """Cross-project edges are hidden unless same authorized project."""
    _ = session
    if from_project_id != to_project_id:
        return False
    if "deny_all" in principal.scopes:
        return False
    return True


def assert_run_project(session: Session, *, run_id: str, expected_project_id: str | None) -> Run:
    run = session.get(Run, run_id)
    if run is None:
        raise EvidenceAuthError("not_found", run_id)
    if expected_project_id and run.project_id != expected_project_id:
        raise EvidenceAuthError("forbidden", "cross-project evidence hidden")
    return run
