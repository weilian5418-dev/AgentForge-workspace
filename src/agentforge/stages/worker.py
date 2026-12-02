"""Queue entry points for stage stopping, fixed candidates, validation and release."""

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import select

from agentforge.artifacts.service import ArtifactService
from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.artifact_bus import FreezeCandidateRequest, VerifyCandidateRequest
from agentforge.contracts.plans import PlanSpec
from agentforge.instances.context_loader import ExecutionContextLoader
from agentforge.instances.worker import process_instance_operation
from agentforge.stages.service import StageService
from agentforge.storage.models import (
    AgentInstanceRow,
    ArtifactCandidateRow,
    InstanceAttemptRow,
    InstanceOperationRow,
    Plan,
    ReviewCycleRow,
    ReviewRequestRow,
    Run,
    StageRow,
    StageSubmissionRow,
)
from agentforge.storage.required import required
from agentforge.storage.uow import unit_of_work_connection


def process_submission(engine: Any, settings: Any, submission_id: Any) -> Any:
    store = ArtifactStore(settings.state_dir / "artifact_store")
    with unit_of_work_connection(engine) as uow:
        sub = required(uow.session, StageSubmissionRow, submission_id)
        if sub is None:
            raise ValueError("Unknown submission")
        stage = required(uow.session, StageRow, sub.stage_id)
        prior_cycle = (
            uow.session.get(ReviewCycleRow, stage.current_review_cycle_id)
            if stage.current_review_cycle_id
            else None
        )
        if sub.manifest_hash and prior_cycle and prior_cycle.status == "decided":
            return {"status": "succeeded"}
        operation_ids = []
        for ref in sub.attempt_refs:
            attempt = required(uow.session, InstanceAttemptRow, ref)
            instance = required(uow.session, AgentInstanceRow, attempt.instance_id)
            key = f"submission-stop:{sub.id}:{ref}"
            op = uow.session.scalar(
                select(InstanceOperationRow).where(InstanceOperationRow.idempotency_key == key)
            )
            if op is None:
                op = InstanceOperationRow(
                    id="iop_" + uuid.uuid4().hex,
                    instance_id=instance.id,
                    attempt_id=ref,
                    kind="request_stop",
                    status="prepared",
                    idempotency_key=key,
                    payload_json={
                        "sessionRef": instance.session_ref,
                        "nativeSessionId": instance.native_session_id,
                        "generation": attempt.generation,
                    },
                )
                uow.session.add(op)
            operation_ids.append(op.id)
    for operation in operation_ids:
        result = process_instance_operation(engine, operation)
        if result["status"] != "succeeded":
            return {"status": "blocked", "reason": "stop_unconfirmed"}
    with unit_of_work_connection(engine) as uow:
        s = uow.session
        sub = required(s, StageSubmissionRow, submission_id)
        stage = required(s, StageRow, sub.stage_id)
        run = required(s, Run, stage.run_id)
        plan = required(s, Plan, (run.id, stage.plan_version))
        spec = PlanSpec.model_validate(plan.spec_json)
        for ref, opid in zip(sub.attempt_refs, operation_ids, strict=True):
            attempt = required(s, InstanceAttemptRow, ref)
            instance = required(s, AgentInstanceRow, attempt.instance_id)
            op = required(s, InstanceOperationRow, opid)
            proof = op.payload_json["stopProof"]
            if proof.get("writesQuiesced") is not True:
                return {"status": "blocked", "reason": "stop_unconfirmed"}
            digest = hashlib.sha256(
                json.dumps(proof, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            ctx = ExecutionContextLoader(s).load(
                instance_id=instance.id, operation_id=opid, require_session=True
            )
            package = next(w for w in spec.work_packages if w.id == attempt.work_package_id)
            for output in package.deliverables:
                existing = s.scalar(
                    select(ArtifactCandidateRow).where(
                        ArtifactCandidateRow.attempt_id == ref,
                        ArtifactCandidateRow.contract_id == output.id,
                    )
                )
                if existing:
                    continue
                candidate = ArtifactService(s, store).freeze_candidate(
                    FreezeCandidateRequest.model_validate(
                        {
                            "projectId": run.project_id,
                            "workspaceId": ctx.workspace_id,
                            "workspaceRoot": ctx.workspace_root,
                            "relativePath": output.relative_path,
                            "contractId": output.id,
                            "contractVersion": 1,
                            "kind": output.kind,
                            "environmentHash": hashlib.sha256(
                                ctx.environment_id.encode()
                            ).hexdigest(),
                            "stopEvidence": {
                                "source": "adapter_host",
                                "operationId": opid,
                                "workspaceId": ctx.workspace_id,
                                "attemptId": ref,
                                "generation": attempt.generation,
                                "evidenceSha256": digest,
                                "writableScope": package.write_scopes[0]
                                if package.write_scopes
                                else ".",
                                "writesQuiesced": proof.get("writesQuiesced") is True,
                                "checkedAt": proof["checkedAt"],
                            },
                        }
                    )
                )
                from agentforge.contracts.documents import DocumentBundle
                from agentforge.document_artifacts.bundle import (
                    BundleFileInput,
                    build_document_bundle,
                )

                doc_bundle: DocumentBundle | None = None
                if output.kind in {"markdown", "pptx"}:
                    try:
                        doc_bundle = build_document_bundle(
                            store=store,
                            project_id=run.project_id,
                            run_id=run.id,
                            entry_candidate_id=candidate.candidate_id,
                            entry_content_hash=candidate.content_hash,
                            entry_relative_path=output.relative_path,
                            contract_hash=candidate.contract_hash,
                            approved_scopes=[output.relative_path],
                            files=[
                                BundleFileInput(
                                    output.relative_path,
                                    candidate.content_hash,
                                    (
                                        "text/markdown"
                                        if output.kind == "markdown"
                                        else "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                                    ),
                                )
                            ],
                            authorize_object=lambda _p, h: store.has(h),
                        )
                    except Exception:  # noqa: BLE001
                        doc_bundle = None
                render_report = None
                needs_render = output.kind == "pptx" and any(
                    v.id in {"pptx_render", "pptx_layout"} for v in output.validators
                )
                if needs_render:
                    from agentforge.document_artifacts.persistence import (
                        persist_render_operation,
                        persist_render_report,
                    )
                    from agentforge.document_artifacts.service import DocumentArtifactService

                    # Heavy render IO — produce evidence then bind via validators (R05).
                    render_op, render_report = DocumentArtifactService(store).request_and_render(
                        state_root=settings.state_dir,
                        candidate_id=candidate.candidate_id,
                        content_hash=candidate.content_hash,
                        bundle_hash=None if doc_bundle is None else doc_bundle.bundle_hash,
                    )
                    persist_render_operation(s, run_id=run.id, operation=render_op)
                    persist_render_report(s, store, operation=render_op, report=render_report)
                for validator in output.validators:
                    # Registry errors are blocked, never replaced with a weaker validator.
                    # Trusted worker supplies approved plan config; clients cannot override it.
                    needs_bundle = validator.id in {
                        "markdown_resources",
                        "markdown_sources",
                    }
                    needs_render_report = validator.id in {"pptx_render", "pptx_layout"}
                    ArtifactService(s, store).verify(
                        VerifyCandidateRequest.model_validate(
                            {
                                "candidateId": candidate.candidate_id,
                                "validatorId": validator.id,
                                "validatorVersion": validator.version,
                            }
                        ),
                        validator_config=dict(validator.config or {}),
                        bundle=doc_bundle if needs_bundle else None,
                        render_report=render_report if needs_render_report else None,
                        bundle_hash=None if doc_bundle is None else doc_bundle.bundle_hash,
                        input_source_versions_hash=(
                            None if doc_bundle is None else doc_bundle.source_versions_hash
                        ),
                    )
        cycle = StageService(s, store=store).complete_stop_and_freeze(sub.id)
        # Semantic review requests remain explicit structured tasks. D09 transports them.
        for req in s.scalars(
            select(ReviewRequestRow).where(
                ReviewRequestRow.review_cycle_id == cycle.review_cycle_id
            )
        ).all():
            from agentforge.contracts.messages import MessageCreateRequest
            from agentforge.messaging.service import MessageService

            for reviewer in req.legal_responder_refs:
                MessageService(s).create(
                    run.id,
                    MessageCreateRequest.model_validate(
                        {
                            "idempotencyKey": req.id,
                            "recipientRefs": [reviewer],
                            "stageId": stage.id,
                            "replyRequired": True,
                            "requestId": req.id,
                            "payload": {
                                "type": "clarification.request",
                                "question": "Review the fixed candidate set. Return a signed structured ReviewReport for request "
                                + req.id,
                                "contextRefs": [cycle.candidate_set_id],
                            },
                        }
                    ),
                    sender_ref="platform:review",
                )
        result = StageService(s, store=store).apply_evaluation(stage.id)
        return {"status": result.get("status", "released")}
