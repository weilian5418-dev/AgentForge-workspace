"""Instantiate preview snapshots, hash, lifecycle, and freshness checks."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from agentforge.contracts.templates import (
    TemplateDocumentV3,
    TemplatePreviewRequest,
    TemplatePreviewResponse,
)
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.storage.models import TemplatePreviewRow
from agentforge.templates.authorization import (
    TemplateAuthError,
    authorize_template_version,
    load_target_context,
)
from agentforge.templates.bindings import (
    build_logical_id_map,
    hash_bindings,
    resolve_input_slots,
)
from agentforge.templates.compiler import compile_template_for_target
from agentforge.templates.contracts import ParameterResolutionError, TemplateYamlError
from agentforge.templates.hashing import PREVIEW_HASH_ALGO_VERSION, compute_preview_hash
from agentforge.templates.matching import (
    load_capability_facts,
    match_report_as_json,
    match_role_candidates,
)
from agentforge.templates.parameters import (
    resolve_parameter_values,
    validate_parameter_specs,
    validate_resolved_plan_fields,
)
from agentforge.templates.repository import TemplateRepository

PREVIEW_TTL = timedelta(minutes=15)


class TemplatePreviewError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def build_preview_snapshot(
    *,
    template_version_id: str,
    template_content_hash: str,
    target_facts: dict[str, Any],
    parameters: dict[str, str | int | bool],
    input_bindings: dict[str, str],
    parameters_hash: str,
    binding_hash: str,
    resolved_plan: dict[str, Any],
    compilation: dict[str, Any],
    role_matches: list[dict[str, Any]],
    id_map: dict[str, Any],
    validator_fingerprint: str,
    check_fingerprint: str,
) -> dict[str, Any]:
    return {
        "previewAlgoVersion": PREVIEW_HASH_ALGO_VERSION,
        "templateVersionId": template_version_id,
        "templateContentHash": template_content_hash,
        "parameters": parameters,
        "parametersHash": parameters_hash,
        "inputBindings": input_bindings,
        "bindingHash": binding_hash,
        "target": target_facts,
        "resolvedPlanSpec": resolved_plan,
        "compilation": compilation,
        "roleMatches": role_matches,
        "idMap": id_map,
        "validatorFingerprint": validator_fingerprint,
        "checkFingerprint": check_fingerprint,
    }


def save_preview_result(
    session: Session,
    *,
    principal: AuthenticatedPrincipal,
    run_id: str,
    template_version_id: str,
    parameters: dict[str, Any],
    bindings: dict[str, str],
    payload: dict[str, Any],
    preview_hash: str,
    expires_at: datetime,
) -> TemplatePreviewRow:
    row = TemplatePreviewRow(
        id=f"tprev_{uuid.uuid4().hex}",
        preview_kind="instantiate",
        principal=principal.actor_ref,
        run_id=run_id,
        template_version_id=template_version_id,
        source_run_id=None,
        source_plan_version=None,
        parameters_json=parameters,
        bindings_json=bindings,
        payload_json=payload,
        preview_hash=preview_hash,
        export_hash=None,
        lifecycle="active",
        expires_at=expires_at,
        created_at=_now(),
        applied_at=None,
    )
    TemplateRepository(session).save_preview(row)
    return row


def read_preview(session: Session, preview_id: str) -> TemplatePreviewRow:
    row = TemplateRepository(session).get_preview(preview_id)
    if row is None:
        raise TemplatePreviewError("preview_not_found", "Template preview not found")
    return row


def check_preview_freshness(
    session: Session,
    row: TemplatePreviewRow,
    *,
    expected_preview_hash: str | None = None,
    expected_status_version: int | None = None,
    expected_plan_version: int | None = None,
) -> dict[str, Any]:
    if row.preview_kind != "instantiate":
        raise TemplatePreviewError("preview_kind_mismatch", "Not an instantiate preview")
    if expected_preview_hash is not None and row.preview_hash != expected_preview_hash:
        raise TemplatePreviewError("preview_hash_mismatch", "expectedPreviewHash mismatch")
    now = _now()
    if row.lifecycle != "active":
        raise TemplatePreviewError("preview_not_active", f"Preview lifecycle is {row.lifecycle}")
    if row.expires_at is not None and row.expires_at <= now:
        row.lifecycle = "expired"
        raise TemplatePreviewError("preview_expired", "Preview has expired")

    raw_payload = row.payload_json
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
    target_obj = payload.get("target")
    target_facts: dict[str, Any] = target_obj if isinstance(target_obj, dict) else {}
    if row.run_id is None or row.template_version_id is None:
        raise TemplatePreviewError("preview_corrupt", "Instantiate preview missing run/version")

    template, version = authorize_template_version(
        session,
        AuthenticatedPrincipal(
            credential_id="preview",
            credential_version=1,
            actor_ref=row.principal,
        ),
        row.template_version_id,
    )
    if template.status != "active":
        raise TemplatePreviewError("template_archived", "Template archived since preview")
    if version.content_hash != payload.get("templateContentHash"):
        raise TemplatePreviewError("preview_stale", "Template content changed since preview")

    # Re-load target under caller-supplied principal is done by apply; here verify stored facts.
    from agentforge.storage.models import Project, Run

    run = session.get(Run, row.run_id, with_for_update=True, populate_existing=True)
    if run is None:
        raise TemplatePreviewError("run_not_found", "Run not found")
    if expected_status_version is not None and run.status_version != expected_status_version:
        raise TemplatePreviewError("preview_stale", "Run statusVersion changed")
    if expected_plan_version != run.plan_version:
        # both may be None
        raise TemplatePreviewError("preview_stale", "Run planVersion changed")
    if str(target_facts.get("statusVersion")) != str(run.status_version):
        raise TemplatePreviewError("preview_stale", "Preview target statusVersion drifted")
    stored_plan = target_facts.get("planVersion")
    if stored_plan != run.plan_version:
        raise TemplatePreviewError("preview_stale", "Preview target planVersion drifted")
    if target_facts.get("baselineId") != run.baseline_id:
        raise TemplatePreviewError("preview_stale", "Baseline changed")
    if list(target_facts.get("inputIds") or []) != list(run.input_refs or []):
        raise TemplatePreviewError("preview_stale", "Run inputs changed")

    project = session.get(Project, run.project_id)
    if project is None or project.grant_status != "active":
        raise TemplatePreviewError("preview_stale", "Project grant inactive")
    if target_facts.get("grantId") != project.directory_grant_id:
        raise TemplatePreviewError("preview_stale", "Directory grant changed")
    return payload


def preview_for_run(
    session: Session,
    principal: AuthenticatedPrincipal,
    run_id: str,
    request: TemplatePreviewRequest,
) -> TemplatePreviewResponse:
    try:
        target = load_target_context(session, principal, run_id)
    except TemplateAuthError as exc:
        raise TemplatePreviewError(exc.code, exc.message) from exc
    if target.run.status_version != request.expected_status_version:
        raise TemplatePreviewError("status_version_conflict", "Run statusVersion mismatch")
    if target.run.plan_version != request.expected_plan_version:
        raise TemplatePreviewError("plan_version_conflict", "expectedPlanVersion mismatch")

    try:
        _template, version = authorize_template_version(
            session, principal, request.template_version_id
        )
    except TemplateAuthError as exc:
        raise TemplatePreviewError(exc.code, exc.message) from exc

    document = TemplateDocumentV3.model_validate(version.document_json)
    try:
        validate_parameter_specs(document)
        resolved = resolve_parameter_values(document.parameters, dict(request.parameters))
        if resolved.missing_required:
            # Persist a needs_input preview rather than hard-failing parse.
            pass
        values = resolved.values
        if not resolved.missing_required:
            document = validate_resolved_plan_fields(document, values)
        input_bindings = resolve_input_slots(
            document, target, {k: str(v) for k, v in request.input_bindings.items()}
        )
    except (ParameterResolutionError, TemplateYamlError) as exc:
        raise TemplatePreviewError(exc.code, exc.message) from exc

    parameters_hash, binding_hash = hash_bindings(
        {k: values.get(k) for k in document.parameters if k in values},
        input_bindings,
    )
    id_map = build_logical_id_map(
        document,
        target=target,
        parameters_hash=parameters_hash,
        bindings_hash=binding_hash,
        template_content_hash=version.content_hash,
    )

    from agentforge.artifacts.validators import default_registry
    from agentforge.integration.checks import default_registry as check_registry

    vreg = default_registry()
    creg = check_registry()
    validator_fingerprint = ",".join(f"{a}@{b}" for a, b in vreg.list_keys())
    check_fingerprint = ",".join(f"{a}@{b}" for a, b in creg.list_ids())

    if resolved.missing_required:
        compilation = {
            "status": "needs_input",
            "issues": [
                {
                    "code": "parameter_missing",
                    "severity": "error",
                    "message": f"Missing required parameters: {', '.join(resolved.missing_required)}",
                }
            ],
        }
        plan_dump: dict[str, Any] | None = None
        role_matches: list[dict[str, Any]] = []
        apply_allowed = False
        next_action: str = "fix_inputs"
        status = "needs_input"
    else:
        compiled = compile_template_for_target(
            document, target, id_map, validators=vreg, checks=creg
        )
        compilation = compiled.report.model_dump(mode="json", by_alias=True)
        plan_dump = compiled.spec.model_dump(mode="json", by_alias=True)
        facts = load_capability_facts(session)
        role_matches = match_report_as_json(match_role_candidates(list(document.plan.roles), facts))
        status = compiled.report.status
        apply_allowed = status == "valid"
        next_action = (
            "apply" if apply_allowed else ("blocked" if status == "blocked" else "fix_inputs")
        )

    target_facts = {
        "runId": target.run.id,
        "projectId": target.project.id,
        "statusVersion": target.run.status_version,
        "planVersion": target.run.plan_version,
        "baselineId": target.baseline_id,
        "inputIds": list(target.input_ids),
        "grantId": target.grant_id,
        "grantVersion": target.grant_version,
        "directoryIdentity": target.directory_identity,
    }
    snapshot = build_preview_snapshot(
        template_version_id=version.id,
        template_content_hash=version.content_hash,
        target_facts=target_facts,
        parameters={k: values[k] for k in values},
        input_bindings=input_bindings,
        parameters_hash=parameters_hash,
        binding_hash=binding_hash,
        resolved_plan=plan_dump or {},
        compilation=compilation,
        role_matches=role_matches,
        id_map={
            "roles": id_map.roles,
            "stages": id_map.stages,
            "workPackages": id_map.work_packages,
            "artifacts": id_map.artifacts,
            "seed": id_map.seed,
        },
        validator_fingerprint=validator_fingerprint,
        check_fingerprint=check_fingerprint,
    )
    preview_hash = compute_preview_hash(snapshot)
    expires_at = _now() + PREVIEW_TTL
    row = save_preview_result(
        session,
        principal=principal,
        run_id=target.run.id,
        template_version_id=version.id,
        parameters={k: values[k] for k in values},
        bindings=input_bindings,
        payload=snapshot,
        preview_hash=preview_hash,
        expires_at=expires_at,
    )
    session.flush()
    return TemplatePreviewResponse(
        preview_id=row.id,
        run_id=target.run.id,
        template_version_id=version.id,
        preview_hash=preview_hash,
        compilation_status=status,  # type: ignore[arg-type]
        lifecycle="active",
        expires_at=expires_at.isoformat(),
        plan_spec=plan_dump,
        diagnostics=[
            item if isinstance(item, dict) else {"message": str(item)}
            for item in (compilation.get("issues") or [])
        ],
        role_matches=role_matches,
        next_action=next_action,  # type: ignore[arg-type]
        apply_allowed=apply_allowed,
    )
