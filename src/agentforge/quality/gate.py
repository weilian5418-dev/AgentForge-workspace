"""Pure release-gate evaluator — no I/O (D20-04)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Literal

from agentforge.contracts.quality import (
    GateDecision,
    GateFinding,
    OpenDefect,
    ReleaseGateEvaluation,
    ReleaseScope,
    VerifiedEvidenceSet,
)
from agentforge.quality.policy import (
    HARD_BLOCKER_CATEGORIES,
    POLICY_VERSION,
    evaluate_required_predicate,
)
from agentforge.quality.requirements import ALWAYS_REQUIRED_IDS


def build_gate_findings(
    evidence: VerifiedEvidenceSet,
    scope: ReleaseScope,
    defects: Iterable[OpenDefect],
) -> list[GateFinding]:
    findings: list[GateFinding] = []
    if not evidence.results:
        findings.append(
            GateFinding(
                code="empty_evidence_set",
                severity="gap",
                detail="empty required matrix cannot pass",
            )
        )

    seen_req = {r.requirement_id for r in evidence.results}
    for rid in sorted(ALWAYS_REQUIRED_IDS):
        if rid in scope.disabled_optional:
            continue
        if rid not in seen_req and rid in scope.requirement_ids:
            findings.append(
                GateFinding(
                    code="missing_required_result",
                    severity="gap",
                    detail=f"no case result for {rid}",
                    requirement_id=rid,
                )
            )

    candidate_ids = {r.candidate_id for r in evidence.results}
    if len(candidate_ids) > 1 or (evidence.results and evidence.candidate_id not in candidate_ids):
        findings.append(
            GateFinding(
                code="mixed_candidate_evidence",
                severity="blocker",
                detail="evidence spans multiple candidates",
            )
        )

    all_skip = bool(evidence.results) and all(
        r.outcome in {"skipped", "xfail", "not_run"} for r in evidence.results
    )
    if all_skip:
        findings.append(
            GateFinding(
                code="all_skipped_or_xfail",
                severity="blocker",
                detail="full skip/xfail matrix is not a pass",
            )
        )

    for r in evidence.results:
        pred = evaluate_required_predicate(
            requirement_id=r.requirement_id,
            outcome=r.outcome,
            evidence_level=r.evidence_level,
            scope=scope,
        )
        if not pred["ok"]:
            sev: Literal["blocker", "gap"] = (
                "blocker" if pred["code"] == "required_failed" else "gap"
            )
            findings.append(
                GateFinding(
                    code=pred["code"],
                    severity=sev,
                    detail=f"{r.test_case_id}:{r.outcome}",
                    requirement_id=r.requirement_id,
                )
            )
        if r.outcome == "xpass":
            findings.append(
                GateFinding(
                    code="xpass_needs_retest",
                    severity="gap",
                    detail="xpass requires verified defect closure retest",
                    requirement_id=r.requirement_id,
                )
            )

    for d in defects:
        if d.closed:
            continue
        if d.severity == "hard_blocker" or d.category in HARD_BLOCKER_CATEGORIES:
            findings.append(
                GateFinding(
                    code=f"open_hard_blocker:{d.defect_id}",
                    severity="blocker",
                    detail=d.title,
                )
            )
        elif d.severity == "p1":
            findings.append(
                GateFinding(
                    code=f"open_p1:{d.defect_id}",
                    severity="blocker",
                    detail=d.title,
                )
            )
    return findings


def evaluate_release_gate(
    evidence: VerifiedEvidenceSet,
    scope: ReleaseScope,
    *,
    defects: list[OpenDefect] | None = None,
    policy_version: str = POLICY_VERSION,
) -> ReleaseGateEvaluation:
    """Pure function: no DB writes, no product calls, no publish side effects."""
    _ = policy_version
    defects = defects if defects is not None else list(evidence.defects)
    findings = build_gate_findings(evidence, scope, defects)

    has_blocker = any(f.severity == "blocker" for f in findings)
    has_gap = any(f.severity == "gap" for f in findings)
    only_optional_na = (
        bool(evidence.results)
        and all(r.outcome == "n_a" for r in evidence.results)
        and not has_blocker
        and not ALWAYS_REQUIRED_IDS.intersection(
            {r.requirement_id for r in evidence.results if r.outcome != "n_a"}
        )
    )

    decision: GateDecision
    if has_blocker:
        decision = "needs_fix"
    elif has_gap or not evidence.results:
        decision = "needs_verification"
    elif only_optional_na:
        decision = "optional_n_a"
    else:
        decision = "passed"

    # failed + missing → needs_fix (already via blocker from required_failed)
    return ReleaseGateEvaluation(
        evaluation_id="geval_" + uuid.uuid4().hex,
        decision=decision,
        candidate_id=evidence.candidate_id,
        scope_hash=scope.scope_hash,
        evidence_set_hash=evidence.set_hash,
        findings=findings,
        release_eligible=(decision == "passed"),
        published=False,
        actual_release_decision_recorded=False,
    )
