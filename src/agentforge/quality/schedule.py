"""Fixed matrix scheduling — unknown cannot drop the denominator (D20-06)."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from agentforge.contracts.quality import CampaignPlan, ReleaseScope
from agentforge.quality.requirements import ALWAYS_REQUIRED_IDS, requirement_by_id


def expand_required_cases(scope: ReleaseScope) -> list[dict[str, Any]]:
    catalog = requirement_by_id()
    cases: list[dict[str, Any]] = []
    for rid in scope.requirement_ids:
        if rid in scope.disabled_optional:
            cases.append(
                {
                    "testCaseId": f"case_{rid}_na",
                    "requirementId": rid,
                    "expectedOutcomeIfDisabled": "n_a",
                    "minEvidenceLevel": catalog[rid].min_evidence_level
                    if rid in catalog
                    else "unit_mechanism",
                }
            )
            continue
        if rid in ALWAYS_REQUIRED_IDS or rid in catalog:
            spec = catalog.get(rid)
            cases.append(
                {
                    "testCaseId": f"case_{rid}_primary",
                    "requirementId": rid,
                    "minEvidenceLevel": spec.min_evidence_level if spec else "unit_mechanism",
                    "required": True,
                }
            )
    return cases


def build_campaign_plan(
    *,
    candidate_id: str,
    scope: ReleaseScope,
    policy_version: str = "gate-policy-v1",
    execute: bool = False,
) -> CampaignPlan:
    cases = expand_required_cases(scope)
    body = {
        "candidateId": candidate_id,
        "scopeId": scope.scope_id,
        "scopeHash": scope.scope_hash,
        "policyVersion": policy_version,
        "cases": cases,
        "execute": False,  # hash ignores caller execute until authorized
    }
    plan_hash = hashlib.sha256(
        json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    return CampaignPlan(
        plan_id="qplan_" + uuid.uuid4().hex,
        plan_hash=plan_hash,
        candidate_id=candidate_id,
        scope_id=scope.scope_id,
        policy_version=policy_version,
        execute=execute,
        authorization_status="not_authorized",
        lane_policy={
            "offlineMechanism": "required",
            "realDatabase": "required",
            "realDualProduct": "required",
            "isolatedInstallRestore": "required",
        },
    )


def audit_coverage_gaps(scope: ReleaseScope, executed_requirement_ids: set[str]) -> dict[str, Any]:
    required = set(scope.requirement_ids) - set(scope.disabled_optional)
    missing = sorted(required - executed_requirement_ids)
    return {
        "ok": len(missing) == 0,
        "missingRequirementIds": missing,
        "denominator": len(required),
        "executed": len(executed_requirement_ids & required),
        "note": "unknown/not_run remain in denominator — cannot drop",
    }
