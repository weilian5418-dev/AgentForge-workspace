"""Principal / template / run / directory authorization for template flows."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from agentforge.projects.grants import GrantError, require_active_grant
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.storage.models import (
    CollaborationTemplateRow,
    CollaborationTemplateVersionRow,
    Project,
    Run,
)
from agentforge.templates.repository import TemplateRepository


class TemplateAuthError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class TargetContext:
    run: Run
    project: Project
    principal: AuthenticatedPrincipal
    grant_id: str
    grant_version: int
    baseline_id: str
    input_ids: tuple[str, ...]
    directory_identity: str


def require_principal(principal: AuthenticatedPrincipal) -> None:
    if not principal.credential_id or not principal.actor_ref:
        raise TemplateAuthError("unauthorized", "principal required")
    if "deny_all" in principal.scopes:
        raise TemplateAuthError("forbidden", "principal denied")


def authorize_template_read(
    session: Session,
    principal: AuthenticatedPrincipal,
    template_id: str,
) -> CollaborationTemplateRow:
    require_principal(principal)
    row = session.get(CollaborationTemplateRow, template_id)
    if row is None:
        raise TemplateAuthError("template_not_found", "Template not found")
    # Local single-tenant: authenticated principals may read active catalog entries.
    return row


def authorize_template_version(
    session: Session,
    principal: AuthenticatedPrincipal,
    version_id: str,
) -> tuple[CollaborationTemplateRow, CollaborationTemplateVersionRow]:
    require_principal(principal)
    repo = TemplateRepository(session)
    version = repo.get_version(version_id)
    if version is None:
        raise TemplateAuthError("template_version_not_found", "Template version not found")
    template = authorize_template_read(session, principal, version.template_id)
    if template.status != "active":
        raise TemplateAuthError("template_archived", "Template is archived")
    return template, version


def load_target_context(
    session: Session,
    principal: AuthenticatedPrincipal,
    run_id: str,
) -> TargetContext:
    require_principal(principal)
    run = session.get(Run, run_id, with_for_update=True, populate_existing=True)
    if run is None:
        raise TemplateAuthError("run_not_found", "Run not found")
    project = session.get(Project, run.project_id, with_for_update=True, populate_existing=True)
    if project is None:
        raise TemplateAuthError("project_not_found", "Project not found")
    if project.grant_status != "active":
        raise TemplateAuthError("grant_inactive", "Directory grant inactive")
    try:
        grant = require_active_grant(session, project.directory_grant_id)
    except GrantError as exc:
        raise TemplateAuthError(exc.code, exc.message) from exc
    if run.status not in {"planning", "blocked", "awaiting_confirmation", "draft", "preflight"}:
        raise TemplateAuthError(
            "run_not_modifiable",
            f"Run status {run.status} cannot accept template application",
        )
    if run.baseline_id is None:
        raise TemplateAuthError("baseline_required", "Run baseline is not pinned")
    input_ids = tuple(str(item) for item in (run.input_refs or []))
    return TargetContext(
        run=run,
        project=project,
        principal=principal,
        grant_id=grant.id,
        grant_version=int(grant.grant_version),
        baseline_id=run.baseline_id,
        input_ids=input_ids,
        directory_identity=grant.directory_identity,
    )
