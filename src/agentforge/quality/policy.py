"""Versioned gate predicates and hard-blocker categories (D20-04)."""

from __future__ import annotations

from typing import Any

from agentforge.contracts.quality import CaseOutcome, EvidenceLevel, ReleaseScope
from agentforge.quality.requirements import ALWAYS_REQUIRED_IDS, requirement_by_id

POLICY_VERSION = "gate-policy-v1"

HARD_BLOCKER_CATEGORIES = frozenset(
    {
        "unauthorized_write",
        "private_session_attach",
        "credential_leak",
        "bad_candidate_consume",
        "gate_false_release",
        "legacy_execution_pollution",
        "duplicate_irreversible_side_effect",
        "unrun_check_simulated_pass",
        "expired_auth_honored",
    }
)

TERMINAL_GAP_OUTCOMES: frozenset[CaseOutcome] = frozenset(
    {"not_run", "skipped", "blocked", "unknown", "stale", "invalid", "xfail", "xpass"}
)


def evaluate_required_predicate(
    *,
    requirement_id: str,
    outcome: CaseOutcome,
    evidence_level: EvidenceLevel,
    scope: ReleaseScope,
) -> dict[str, Any]:
    catalog = requirement_by_id()
    spec = catalog.get(requirement_id)
    if spec is None:
        return {"ok": False, "code": "unknown_requirement"}
    if requirement_id in scope.disabled_optional and spec.optional_when_disabled:
        if outcome == "n_a":
            return {"ok": True, "code": "optional_na"}
        return {"ok": False, "code": "optional_needs_na_outcome"}
    if spec.required or requirement_id in ALWAYS_REQUIRED_IDS:
        if outcome == "n_a":
            return {"ok": False, "code": "required_cannot_na"}
        if outcome == "failed":
            return {"ok": False, "code": "required_failed"}
        if outcome in TERMINAL_GAP_OUTCOMES:
            return {"ok": False, "code": f"required_gap:{outcome}"}
        if outcome != "passed":
            return {"ok": False, "code": f"required_not_passed:{outcome}"}
        # Level check is informational here; verifier already may invalidate.
        return {"ok": True, "code": "required_passed", "evidenceLevel": evidence_level}
    return {"ok": True, "code": "non_required"}
