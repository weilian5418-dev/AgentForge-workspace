"""Apply an instantiate preview as a D08 proposed plan (never execution)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from agentforge.contracts.templates import TemplateApplyRequest, TemplateApplyResponse
from agentforge.planning.service import PlanningError, PlanningService
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.storage.hashing import request_content_hash
from agentforge.storage.models import TemplateApplicationRow
from agentforge.templates.authorization import TemplateAuthError, load_target_context
from agentforge.templates.compiler import TrustedTemplateProposal
from agentforge.templates.preview import TemplatePreviewError, check_preview_freshness, read_preview
from agentforge.templates.repository import TemplateRepository, TemplateRepositoryError


class TemplateApplyError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def build_next_actions() -> dict[str, Any]:
    return {
        "nextAction": "assign_roles",
        "requiresRoleAssignment": True,
        "requiresPlanConfirmation": True,
        "executionStarted": False,
    }


def record_application(
    session: Session,
    *,
    preview_id: str,
    run_id: str,
    plan_version: int,
    template_version_id: str,
    template_content_hash: str,
    preview_hash: str,
    parameters_hash: str,
    binding_hash: str,
    applied_by: str,
    idempotency_key: str | None,
) -> TemplateApplicationRow:
    row = TemplateApplicationRow(
        id=f"tapp_{uuid.uuid4().hex}",
        preview_id=preview_id,
        run_id=run_id,
        plan_version=plan_version,
        template_version_id=template_version_id,
        template_content_hash=template_content_hash,
        preview_hash=preview_hash,
        parameters_hash=parameters_hash,
        binding_hash=binding_hash,
        applied_by=applied_by,
        idempotency_key=idempotency_key,
        created_at=_now(),
    )
    TemplateRepository(session).insert_application(row)
    return row


def apply_preview(
    session: Session,
    principal: AuthenticatedPrincipal,
    preview_id: str,
    request: TemplateApplyRequest,
    *,
    idempotency_key: str | None = None,
) -> TemplateApplyResponse:
    if not principal.credential_id or not principal.actor_ref:
        raise TemplateApplyError("unauthorized", "principal required")

    repo = TemplateRepository(session)
    body = {
        "previewId": preview_id,
        "expectedPreviewHash": request.expected_preview_hash,
        "expectedStatusVersion": request.expected_status_version,
        "expectedPlanVersion": request.expected_plan_version,
    }
    operation = "templates.apply"
    if idempotency_key:
        request_hash = request_content_hash(
            operation_type=operation,
            target_refs={"previewId": preview_id},
            body=body,
        )
        try:
            prior = repo.find_idempotent_result(
                identity_scope=preview_id,
                operation_type=operation,
                request_key=idempotency_key,
                request_hash=request_hash,
            )
        except TemplateRepositoryError as exc:
            raise TemplateApplyError(exc.code, exc.message) from exc
        if prior is not None and prior.response_json:
            return TemplateApplyResponse.model_validate(prior.response_json)

    try:
        row = read_preview(session, preview_id)
        if row.principal != principal.actor_ref:
            raise TemplateApplyError("forbidden", "Preview does not belong to principal")
        payload = check_preview_freshness(
            session,
            row,
            expected_preview_hash=request.expected_preview_hash,
            expected_status_version=request.expected_status_version,
            expected_plan_version=request.expected_plan_version,
        )
        target = load_target_context(session, principal, row.run_id or "")
    except TemplatePreviewError as exc:
        code = "preview_stale" if exc.code.startswith("preview_") else exc.code
        if exc.code in {"preview_expired", "preview_hash_mismatch", "preview_not_active"}:
            code = exc.code
        raise TemplateApplyError(code, exc.message) from exc
    except TemplateAuthError as exc:
        raise TemplateApplyError(exc.code, exc.message) from exc

    compilation_obj = payload.get("compilation")
    compilation: dict[str, Any] = compilation_obj if isinstance(compilation_obj, dict) else {}
    if compilation.get("status") != "valid":
        raise TemplateApplyError(
            "preview_not_applicable",
            "Only valid previews can be applied",
        )
    plan_spec_data = payload.get("resolvedPlanSpec")
    if not isinstance(plan_spec_data, dict) or not plan_spec_data:
        raise TemplateApplyError("preview_corrupt", "Preview missing resolved PlanSpec")

    from agentforge.contracts.plans import PlanSpec

    spec = PlanSpec.model_validate(plan_spec_data)
    trusted = TrustedTemplateProposal(
        spec=spec,
        template_version_id=str(payload.get("templateVersionId") or row.template_version_id),
        template_content_hash=str(payload.get("templateContentHash") or ""),
        preview_hash=row.preview_hash,
        summary=spec.goal,
        source_metadata={"previewId": row.id},
    )

    planning = PlanningService(session)
    try:
        plan_response = planning.propose_from_template(
            target.run.id,
            trusted,
            expected_status_version=request.expected_status_version,
            expected_plan_version=request.expected_plan_version,
        )
    except PlanningError as exc:
        raise TemplateApplyError(exc.code, exc.message) from exc

    application = record_application(
        session,
        preview_id=row.id,
        run_id=target.run.id,
        plan_version=plan_response.plan_version,
        template_version_id=trusted.template_version_id,
        template_content_hash=trusted.template_content_hash,
        preview_hash=row.preview_hash,
        parameters_hash=str(payload.get("parametersHash") or ""),
        binding_hash=str(payload.get("bindingHash") or ""),
        applied_by=principal.actor_ref,
        idempotency_key=idempotency_key,
    )
    row.lifecycle = "applied"
    row.applied_at = _now()
    repo.append_catalog_audit(
        action="apply",
        actor=principal.actor_ref,
        request_id=None,
        template_id=None,
        template_version_id=trusted.template_version_id,
        run_id=target.run.id,
        content_hash=trusted.template_content_hash,
        summary={
            "previewId": row.id,
            "applicationId": application.id,
            "planVersion": plan_response.plan_version,
        },
        now=_now(),
    )
    # Typed run fact for correlation (safe summary only).
    from agentforge.storage.event_log import append_fact

    append_fact(
        session,
        target.run.id,
        "template.applied",
        {
            "previewId": row.id,
            "applicationId": application.id,
            "templateVersionId": trusted.template_version_id,
            "templateContentHash": trusted.template_content_hash,
            "planVersion": plan_response.plan_version,
            "previewHash": row.preview_hash,
            "actor": principal.actor_ref,
        },
    )

    next_actions = build_next_actions()
    response = TemplateApplyResponse(
        application_id=application.id,
        preview_id=row.id,
        run_id=target.run.id,
        plan_version=plan_response.plan_version,
        template_version_id=trusted.template_version_id,
        preview_hash=row.preview_hash,
        plan=plan_response.model_dump(mode="json", by_alias=True),
        next_action="assign_roles",
        requires_role_assignment=bool(next_actions["requiresRoleAssignment"]),
        requires_plan_confirmation=bool(next_actions["requiresPlanConfirmation"]),
        execution_started=False,
    )
    if idempotency_key:
        repo.store_idempotent_result(
            identity_scope=preview_id,
            operation_type=operation,
            request_key=idempotency_key,
            body=body,
            response=response.model_dump(mode="json", by_alias=True),
            status_code=200,
        )
    session.flush()
    return response
