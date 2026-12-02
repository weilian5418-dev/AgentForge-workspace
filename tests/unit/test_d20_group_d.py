"""D20 Group D: defects, support claims, evidence index, readiness review."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentforge.contracts.quality import VerifiedEvidenceSet
from agentforge.quality.defects import (
    DefectError,
    bind_fix_candidate,
    open_defect,
    plan_impacted_retest,
    verify_defect_closure,
)
from agentforge.quality.reports import (
    audit_public_claims,
    build_release_evidence_index,
    evaluate_campaign,
    persist_gate_evaluation,
    record_readiness_review,
    render_acceptance_summary,
    verify_declared_support,
    verify_release_inventory,
)
from agentforge.quality.repository import QaRepository
from agentforge.quality.scope import freeze_release_scope


def test_cannot_open_hard_blocker_as_p2() -> None:
    with pytest.raises(DefectError):
        open_defect(
            severity="p2",
            category="unauthorized_write",
            title="write",
        )


def test_fix_candidate_must_differ() -> None:
    defect = open_defect(severity="p1", category="logic", title="bug")
    binding = bind_fix_candidate(
        defect,
        fix_candidate_id="cand_old",
        original_candidate_id="cand_old",
    )
    assert binding["ok"] is False
    assert "fix_candidate_same_as_broken" in binding["blockers"]


def test_closure_rejects_best_of_and_old_wheel() -> None:
    defect = open_defect(severity="p1", category="logic", title="bug")
    binding = bind_fix_candidate(
        defect, fix_candidate_id="cand_fix", original_candidate_id="cand_old"
    )
    plan = plan_impacted_retest(defect, original_negative_case_ids=["case_neg"])
    result = verify_defect_closure(
        defect,
        fix_binding=binding,
        retest_plan=plan,
        retest_results=[{"testCaseId": "case_neg", "outcome": "passed", "candidateId": "cand_fix"}],
        evidence={"usedOldWheel": True, "bestOfCherryPick": True},
    )
    assert result["ok"] is False
    assert "old_wheel_cannot_close" in result["blockers"]
    assert "best_of_cherry_pick_rejected" in result["blockers"]


def test_closure_requires_all_retest_cases() -> None:
    defect = open_defect(severity="p1", category="logic", title="bug")
    binding = bind_fix_candidate(
        defect, fix_candidate_id="cand_fix", original_candidate_id="cand_old"
    )
    plan = plan_impacted_retest(
        defect,
        original_negative_case_ids=["case_neg"],
        positive_case_ids=["case_pos"],
    )
    result = verify_defect_closure(
        defect,
        fix_binding=binding,
        retest_plan=plan,
        retest_results=[{"testCaseId": "case_neg", "outcome": "passed", "candidateId": "cand_fix"}],
    )
    assert "retest_missing:case_pos" in result["blockers"]


def test_hard_blocker_cannot_risk_accept() -> None:
    defect = open_defect(severity="hard_blocker", category="credential_leak", title="leak")
    binding = bind_fix_candidate(
        defect, fix_candidate_id="cand_fix", original_candidate_id="cand_old"
    )
    plan = plan_impacted_retest(defect, original_negative_case_ids=["case_neg"])
    result = verify_defect_closure(
        defect,
        fix_binding=binding,
        retest_plan=plan,
        retest_results=[{"testCaseId": "case_neg", "outcome": "passed", "candidateId": "cand_fix"}],
        evidence={"riskAccepted": True},
    )
    assert "hard_blocker_cannot_risk_accept" in result["blockers"]


def test_support_overclaim_rejected() -> None:
    result = verify_declared_support(
        {
            "supportMatrix": [
                {
                    "productId": "p1",
                    "adapterId": "a1",
                    "os": "win",
                    "roleCapability": "dev",
                    "level": "controlled_auto",
                    "evidencedLevel": "limited_auto",
                }
            ]
        }
    )
    assert result["ok"] is False
    assert any(b.startswith("overclaimed:") for b in result["blockers"])


def test_inventory_rejects_secrets_and_missing_hashes() -> None:
    result = verify_release_inventory(
        {
            "containsSecrets": True,
            "wheelSha256": None,
            "lockfileHash": "a" * 64,
            "targetAlembicRevision": "20261115_0030",
        }
    )
    assert "inventory_contains_secrets" in result["blockers"]
    assert "missing_wheel_hash" in result["blockers"]


def test_public_claims_reject_absolute_language() -> None:
    result = audit_public_claims(["支持任意产品统一审批", "普通安装说明"])
    assert result["ok"] is False
    assert any("统一审批" in c for c in result["rejectedClaims"])


def test_evaluate_campaign_empty_needs_verification(tmp_path: Path) -> None:
    scope = freeze_release_scope()
    evidence = VerifiedEvidenceSet(
        set_hash="a" * 64,
        candidate_id="cand_d",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        results=[],
    )
    evaluation = evaluate_campaign(evidence=evidence, scope=scope)
    assert evaluation.decision == "needs_verification"
    assert evaluation.published is False
    path = persist_gate_evaluation(evaluation, repository=QaRepository(root=tmp_path / "qa"))
    assert path.is_file()


def test_readiness_review_binds_scope_and_rejects_tamper() -> None:
    scope = freeze_release_scope()
    evidence = VerifiedEvidenceSet(
        set_hash="b" * 64,
        candidate_id="cand_e",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        results=[],
    )
    evaluation = evaluate_campaign(evidence=evidence, scope=scope)
    index = build_release_evidence_index(
        candidate_id="cand_e",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        evidence_set_hash=evidence.set_hash,
        evaluation=evaluation,
    )
    ok = record_readiness_review(
        index=index,
        reviewer_ref="rev_1",
        artifact_ids=["art_1"],
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
    )
    assert ok["ok"] is True
    bad = record_readiness_review(
        index=index,
        reviewer_ref="rev_1",
        artifact_ids=["art_1"],
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        tampered_index=True,
    )
    assert bad["ok"] is False
    assert "index_tampered" in bad["blockers"]


def test_acceptance_summary_never_marks_published() -> None:
    scope = freeze_release_scope()
    evidence = VerifiedEvidenceSet(
        set_hash="c" * 64,
        candidate_id="cand_f",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        results=[],
    )
    evaluation = evaluate_campaign(evidence=evidence, scope=scope)
    index = build_release_evidence_index(
        candidate_id="cand_f",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        evidence_set_hash=evidence.set_hash,
        evaluation=evaluation,
    )
    summary = render_acceptance_summary(evaluation=evaluation, index=index)
    assert summary["published"] is False
    assert summary["actualReleaseDecisionRecorded"] is False
    assert summary["decision"] == "needs_verification"
