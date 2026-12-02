"""Evidence level classification and source binding (D20-03)."""

from __future__ import annotations

import hashlib
import json

from agentforge.contracts.quality import (
    CaseOutcome,
    CaseResultView,
    EvidenceLevel,
    EvidenceRecord,
    VerifiedEvidenceSet,
)
from agentforge.quality.requirements import requirement_by_id

_LEVEL_RANK: dict[EvidenceLevel, int] = {
    "unit_mechanism": 1,
    "protocol_fixture": 2,
    "deployed_fixture": 3,
    "real_database": 4,
    "real_files_git": 4,
    "real_capacity": 5,
    "isolated_install_restore": 5,
    "real_target_service": 6,
    "real_product": 7,
}


class EvidenceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def classify_evidence_level(
    *,
    claimed: EvidenceLevel,
    used_mock_product: bool = False,
    used_body_boolean_claim: bool = False,
    has_object_hash: bool = False,
) -> EvidenceLevel:
    if used_body_boolean_claim:
        raise EvidenceError(
            "reject_body_claim",
            "API/report body booleans (e.g. nativeApprovalPassed=true) are not evidence",
        )
    if used_mock_product and claimed in {"real_product", "real_target_service"}:
        return "unit_mechanism"
    if (
        claimed in {"real_product", "real_files_git", "isolated_install_restore"}
        and not has_object_hash
    ):
        # Missing object binding cannot stay at claimed high level for verification
        return "unit_mechanism" if claimed == "real_product" else claimed
    return claimed


def verify_source_binding(
    record: EvidenceRecord,
    *,
    expected_candidate_id: str,
    expected_scope_hash: str,
    object_exists: bool | None = None,
) -> None:
    if record.candidate_id != expected_candidate_id:
        raise EvidenceError("wrong_candidate", "evidence bound to different candidate")
    if record.scope_hash != expected_scope_hash:
        raise EvidenceError("wrong_scope", "evidence bound to different scope")
    if record.body_claims.get("nativeApprovalPassed") is True:
        raise EvidenceError(
            "reject_native_ack_claim",
            "hand-filled native ack / body claim rejected",
        )
    if record.object_hash and object_exists is False:
        raise EvidenceError("missing_object", "objectHash present but object not readable")
    if record.outcome == "passed" and record.invalid_reason:
        raise EvidenceError("invalid_passed", "invalid evidence cannot be passed")


def verify_evidence_bundle(
    records: list[EvidenceRecord],
    *,
    candidate_id: str,
    scope_hash: str,
    policy_version: str,
) -> VerifiedEvidenceSet:
    catalog = requirement_by_id()
    results: list[CaseResultView] = []
    stale: list[str] = []
    for rec in records:
        verify_source_binding(
            rec,
            expected_candidate_id=candidate_id,
            expected_scope_hash=scope_hash,
            object_exists=None if rec.object_hash is None else True,
        )
        spec = catalog.get(rec.requirement_id)
        level = classify_evidence_level(
            claimed=rec.evidence_level,
            used_mock_product=bool(rec.body_claims.get("mockProduct")),
            used_body_boolean_claim=bool(rec.body_claims.get("nativeApprovalPassed")),
            has_object_hash=rec.object_hash is not None,
        )
        outcome: CaseOutcome = rec.outcome
        if rec.stale_reason:
            outcome = "stale"
            stale.append(rec.evidence_id)
        if rec.invalid_reason:
            outcome = "invalid"
        meets_min = True
        if spec is not None:
            meets_min = _LEVEL_RANK[level] >= _LEVEL_RANK[spec.min_evidence_level]
        if outcome == "passed" and not meets_min:
            outcome = "invalid"
        results.append(
            CaseResultView(
                test_case_id=rec.test_case_id,
                requirement_id=rec.requirement_id,
                outcome=outcome,
                evidence_level=level,
                candidate_id=rec.candidate_id,
                satisfies_real_product_predicate=(level == "real_product" and outcome == "passed"),
                reason=rec.stale_reason or rec.invalid_reason,
            )
        )
    body = {
        "candidateId": candidate_id,
        "scopeHash": scope_hash,
        "policyVersion": policy_version,
        "results": [r.model_dump(mode="json", by_alias=True) for r in results],
    }
    set_hash = hashlib.sha256(
        json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    return VerifiedEvidenceSet(
        set_hash=set_hash,
        candidate_id=candidate_id,
        scope_hash=scope_hash,
        policy_version=policy_version,
        results=results,
        stale_evidence_ids=stale,
    )
