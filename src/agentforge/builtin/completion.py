"""finish_work → quiesce intent → stage.submission preparation (D17-12).

finish only proposes output locations. Freeze/validate/release stay in D06/D10.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from agentforge.builtin.repository import BuiltinRepository
from agentforge.builtin.stop_coordinator import collect_stop_evidence, request_builtin_stop
from agentforge.contracts.stages import StageSubmissionRequest
from agentforge.stages.errors import StageError
from agentforge.stages.service import StageService
from agentforge.storage.models import BuiltinSessionRow


class BuiltinCompletionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def request_finish_work(
    session: Session,
    *,
    session_id: str,
    summary: str,
    output_paths: list[str],
    risks: str | None = None,
) -> dict[str, Any]:
    """Mark session quiescing and record finish intent — does not publish."""
    row = session.get(BuiltinSessionRow, session_id)
    if row is None:
        raise BuiltinCompletionError("SESSION_NOT_FOUND", "builtin session missing")
    if row.status in {"closed", "stopped"}:
        raise BuiltinCompletionError("SESSION_CLOSED", "session already closed/stopped")
    repo = BuiltinRepository(session)
    intent = {
        "summary": summary,
        "outputPaths": output_paths,
        "risks": risks,
        "at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    digest = hashlib.sha256(
        json.dumps(intent, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    repo.insert_step_idempotently(
        session_id=session_id,
        logical_step_id=f"finish_{digest[:16]}",
        kind="finish",
        request_hash=digest,
        instance_attempt_id=row.instance_attempt_id,
        status="succeeded",
    )
    row.status = "quiescing"
    row.control_request = "finish"
    repo.append_session_event(
        session_id=session_id,
        event_type="finish.requested",
        payload={"summaryHash": digest, "outputPaths": output_paths},
    )
    stop = request_builtin_stop(
        session, session_id=session_id, operation_id=f"finish_stop_{digest[:12]}"
    )
    session.flush()
    return {
        "status": "accepted",
        "detail": "finish_intent_recorded_not_published",
        "finishDigest": digest,
        "stop": stop,
        "outputPaths": output_paths,
    }


def prepare_stage_submission(
    session: Session,
    *,
    session_id: str,
    stage_id: str,
    work_package_ids: list[str],
    attempt_refs: list[str],
    output_location_refs: list[str] | None = None,
    note: str | None = None,
    submitter_ref: str,
    require_stop_evidence: bool = True,
) -> dict[str, Any]:
    """After stop evidence, create a StageSubmissionRequest via StageService.

    Does not accept model self-reported passed/released flags.
    """
    row = session.get(BuiltinSessionRow, session_id)
    if row is None:
        raise BuiltinCompletionError("SESSION_NOT_FOUND", "builtin session missing")
    if require_stop_evidence:
        evidence = collect_stop_evidence(session, session_id=session_id)
        if evidence.get("writesQuiesced") is not True:
            raise BuiltinCompletionError(
                "NOT_QUIESCENT",
                evidence.get("detail") or "stop evidence incomplete; cannot submit",
            )
    body = StageSubmissionRequest.model_validate(
        {
            "workPackageIds": work_package_ids,
            "attemptRefs": attempt_refs,
            "outputLocationRefs": output_location_refs or [],
            "note": note,
            "idempotencyKey": f"bsubmit_{session_id}_{hashlib.sha256(''.join(work_package_ids).encode()).hexdigest()[:12]}",
        }
    )
    try:
        accepted = StageService(session).submit(stage_id, body, submitter_ref=submitter_ref)
    except StageError as exc:
        raise BuiltinCompletionError(exc.code, exc.message) from exc
    BuiltinRepository(session).append_session_event(
        session_id=session_id,
        event_type="stage.submission.prepared",
        payload={
            "stageId": stage_id,
            "operationId": accepted.operation_id,
            "status": accepted.status,
        },
    )
    session.flush()
    return {
        "status": accepted.status,
        "operationId": accepted.operation_id,
        "runId": accepted.run_id,
        "detail": "stage_submission_intent_accepted",
    }


def submit_bound_review(
    session: Session,
    *,
    session_id: str,
    review_request_id: str,
    verdict: str,
    findings: list[dict[str, Any]] | None = None,
    responder_instance_id: str,
) -> dict[str, Any]:
    """Independent builtin reviewer path — does not self-approve parent work.

    Actual ReviewReport write goes through existing stage review APIs when wired;
    this records a typed intent with legal responder binding checks.
    """
    row = session.get(BuiltinSessionRow, session_id)
    if row is None:
        raise BuiltinCompletionError("SESSION_NOT_FOUND", "builtin session missing")
    if row.instance_id != responder_instance_id:
        raise BuiltinCompletionError(
            "ILLEGAL_RESPONDER",
            "review must come from the assigned independent builtin instance",
        )
    if verdict not in {"approve", "request_changes", "needs_input"}:
        raise BuiltinCompletionError("INVALID_VERDICT", "unsupported review verdict")
    report_id = f"breview_{uuid.uuid4().hex[:16]}"
    BuiltinRepository(session).append_session_event(
        session_id=session_id,
        event_type="review.response.bound",
        payload={
            "reportId": report_id,
            "reviewRequestId": review_request_id,
            "verdict": verdict,
            "findingsCount": len(findings or []),
            "responderInstanceId": responder_instance_id,
        },
    )
    session.flush()
    return {
        "status": "accepted",
        "reportId": report_id,
        "reviewRequestId": review_request_id,
        "verdict": verdict,
        "detail": "bound_review_intent_recorded",
    }
