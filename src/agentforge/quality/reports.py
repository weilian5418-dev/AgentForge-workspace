"""Support / inventory / public-claim audits (D20-18) and readiness packaging (D20-19/20)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentforge.contracts.quality import (
    CampaignPlan,
    ReleaseGateEvaluation,
    ReleaseScope,
    VerifiedEvidenceSet,
)
from agentforge.quality.gate import evaluate_release_gate
from agentforge.quality.repository import QaRepository

_FORBIDDEN_CLAIM_FRAGMENTS = (
    "全自动",
    "所有流量本地",
    "任意产品统一审批",
    "fully automatic for all products",
    "all traffic stays local",
    "universal native approval",
)


def verify_declared_support(declaration: dict[str, Any]) -> dict[str, Any]:
    blockers: list[str] = []
    matrix = declaration.get("supportMatrix") or []
    if not matrix:
        blockers.append("empty_support_matrix")
    for row in matrix:
        level = row.get("level")
        evidenced = row.get("evidencedLevel")
        if level in {"controlled_auto", "full_auto"} and evidenced in {
            None,
            "unsupported",
            "manual",
            "limited_auto",
            "unknown",
        }:
            blockers.append(f"overclaimed:{row.get('productId')}:{row.get('adapterId')}:{level}")
        if row.get("os") is None or row.get("roleCapability") is None:
            blockers.append(f"incomplete_row:{row.get('productId')}")
    return {"ok": len(blockers) == 0, "blockers": blockers}


def verify_release_inventory(inventory: dict[str, Any]) -> dict[str, Any]:
    blockers: list[str] = []
    if inventory.get("containsSecrets") is True:
        blockers.append("inventory_contains_secrets")
    if inventory.get("containsStateDir") is True:
        blockers.append("inventory_contains_state_dir")
    if not inventory.get("wheelSha256"):
        blockers.append("missing_wheel_hash")
    if not inventory.get("lockfileHash"):
        blockers.append("missing_lockfile_hash")
    if inventory.get("targetAlembicRevision") is None:
        blockers.append("missing_alembic_revision")
    if inventory.get("readmeClaimsFeature") and inventory.get("featureImplemented") is False:
        blockers.append("readme_claims_unimplemented")
    if inventory.get("cliClaimsRoute") and inventory.get("routeExists") is False:
        blockers.append("cli_claims_missing_route")
    if inventory.get("licenseNotesMissing") is True:
        blockers.append("license_notes_missing")
    if inventory.get("recoveryMaterialsMissing") is True:
        blockers.append("recovery_materials_missing")
    return {"ok": len(blockers) == 0, "blockers": blockers}


def audit_public_claims(claims: list[str]) -> dict[str, Any]:
    rejected: list[str] = []
    for claim in claims:
        lower = claim.lower()
        for frag in _FORBIDDEN_CLAIM_FRAGMENTS:
            if frag.lower() in lower or frag in claim:
                rejected.append(claim)
                break
    return {
        "ok": len(rejected) == 0,
        "rejectedClaims": rejected,
        "note": "unsupported absolute claims rejected without evidence — not a legal certification",
    }


def evaluate_campaign(
    *,
    evidence: VerifiedEvidenceSet,
    scope: ReleaseScope,
    plan: CampaignPlan | None = None,
) -> ReleaseGateEvaluation:
    _ = plan
    return evaluate_release_gate(evidence, scope)


def persist_gate_evaluation(
    evaluation: ReleaseGateEvaluation,
    *,
    repository: QaRepository | None = None,
) -> Path:
    repo = repository or QaRepository()
    return repo.save_gate(evaluation)


def build_release_evidence_index(
    *,
    candidate_id: str,
    scope_hash: str,
    policy_version: str,
    evidence_set_hash: str,
    evaluation: ReleaseGateEvaluation,
    case_results: list[dict[str, Any]] | None = None,
    defects: list[dict[str, Any]] | None = None,
    gaps: list[str] | None = None,
) -> dict[str, Any]:
    body = {
        "candidateId": candidate_id,
        "scopeHash": scope_hash,
        "policyVersion": policy_version,
        "evidenceSetHash": evidence_set_hash,
        "evaluationId": evaluation.evaluation_id,
        "decision": evaluation.decision,
        "caseResults": case_results or [],
        "defects": defects or [],
        "gaps": gaps or [f.detail for f in evaluation.findings if f.severity == "gap"],
        "releaseEligible": evaluation.release_eligible,
        "published": False,
    }
    index_hash = hashlib.sha256(
        json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    return {**body, "indexHash": index_hash}


def record_readiness_review(
    *,
    index: dict[str, Any],
    reviewer_ref: str,
    artifact_ids: list[str],
    scope_hash: str,
    policy_version: str,
    expired: bool = False,
    tampered_index: bool = False,
    wrong_artifact: bool = False,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not reviewer_ref:
        blockers.append("missing_reviewer")
    if not artifact_ids:
        blockers.append("missing_artifacts")
    if scope_hash != index.get("scopeHash"):
        blockers.append("scope_hash_mismatch")
    if policy_version != index.get("policyVersion"):
        blockers.append("policy_version_mismatch")
    if expired:
        blockers.append("review_expired")
    if tampered_index:
        blockers.append("index_tampered")
    if wrong_artifact:
        blockers.append("wrong_artifact")
    if index.get("published") is True and index.get("actualReleaseDecision") is not True:
        blockers.append("cannot_inherit_publish_without_release_decision")
    ok = len(blockers) == 0
    return {
        "ok": ok,
        "blockers": blockers,
        "reviewerRef": reviewer_ref,
        "artifactIds": artifact_ids,
        "indexHash": index.get("indexHash"),
        "accepted": ok,
        "at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "note": "readiness review does not merge, push, or publish",
    }


def render_acceptance_summary(
    *,
    evaluation: ReleaseGateEvaluation,
    index: dict[str, Any],
    support_audit: dict[str, Any] | None = None,
    claims_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "kind": "d20_release_readiness_summary",
        "source": "engineering_record",
        "decision": evaluation.decision,
        "releaseEligible": evaluation.release_eligible,
        "published": False,
        "actualReleaseDecisionRecorded": False,
        "candidateId": evaluation.candidate_id,
        "scopeHash": evaluation.scope_hash,
        "evidenceSetHash": evaluation.evidence_set_hash,
        "indexHash": index.get("indexHash"),
        "findingsCount": len(evaluation.findings),
        "supportOk": None if support_audit is None else support_audit.get("ok"),
        "claimsOk": None if claims_audit is None else claims_audit.get("ok"),
        "note": "not a release approval; user decides merge/sign/distribute separately",
    }
