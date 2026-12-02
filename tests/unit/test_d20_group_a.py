"""D20 Group A: scope, candidate, evidence, pure gate, campaign runner."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentforge.contracts.common import SCHEMA_VERSION
from agentforge.contracts.quality import (
    EvidenceRecord,
    OpenDefect,
    VerifiedEvidenceSet,
)
from agentforge.core.config import Settings
from agentforge.quality.artifacts import collect_engineering_results, compare_schema_sets
from agentforge.quality.authorization import AuthorizationError, authorize_campaign_plan
from agentforge.quality.candidates import CandidateError, freeze_candidate
from agentforge.quality.evidence import EvidenceError, verify_evidence_bundle
from agentforge.quality.formal_client import FormalClient
from agentforge.quality.gate import evaluate_release_gate
from agentforge.quality.runner import start_case_run
from agentforge.quality.schedule import build_campaign_plan, expand_required_cases
from agentforge.quality.scope import (
    ScopeError,
    freeze_release_scope,
    load_requirement_baseline,
    validate_optional_exclusions,
)


def test_schema_and_revision_for_d20() -> None:
    assert SCHEMA_VERSION == "1.16"
    assert Settings().expected_alembic_revision == "20261115_0030"


def test_baseline_includes_all_fr_and_faults() -> None:
    baseline = load_requirement_baseline()
    ids = {r.requirement_id for r in baseline["requirements"]}
    for i in range(1, 28):
        assert f"FR-{i:02d}" in ids
    for i in range(1, 21):
        assert f"F-{i:02d}" in ids
    assert "BE-13" in ids
    assert "FR-10" in ids
    assert "FR-26" in ids


def test_scope_rejects_pptx_optional_and_builtin_dual() -> None:
    with pytest.raises(ScopeError):
        validate_optional_exclusions(
            disabled_optional=[],
            decisions=[],
            treat_pptx_optional=True,
        )
    with pytest.raises(ScopeError):
        validate_optional_exclusions(
            disabled_optional=[],
            decisions=[],
            count_builtin_as_external_products=2,
        )
    with pytest.raises(ScopeError):
        validate_optional_exclusions(
            disabled_optional=[],
            decisions=[],
            treat_native_unsupported_as_na=True,
        )
    with pytest.raises(ScopeError):
        freeze_release_scope(omit_fr_ids=["FR-10"])


def test_freeze_scope_disables_be13_with_decision() -> None:
    scope = freeze_release_scope(disable_be13=True)
    assert "BE-13" in scope.disabled_optional
    assert any(d.requirement_id == "BE-13" for d in scope.decisions)
    assert "FR-06" in scope.requirement_ids


def test_candidate_dirty_requires_archive() -> None:
    scope = freeze_release_scope()
    with pytest.raises(CandidateError):
        freeze_candidate(scope=scope, source_dirty=True, source_archive_hash=None)
    cand = freeze_candidate(
        scope=scope,
        source_dirty=True,
        source_archive_hash="c" * 64,
    )
    assert cand.source_archive_hash == "c" * 64


def test_evidence_rejects_body_native_claim() -> None:
    scope = freeze_release_scope()
    rec = EvidenceRecord(
        evidence_id="ev_1",
        requirement_id="FR-26",
        test_case_id="case_native",
        candidate_id="cand_1",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        evidence_level="real_product",
        outcome="passed",
        measured_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        body_claims={"nativeApprovalPassed": True},
    )
    with pytest.raises(EvidenceError):
        verify_evidence_bundle(
            [rec],
            candidate_id="cand_1",
            scope_hash=scope.scope_hash,
            policy_version="gate-policy-v1",
        )


def test_gate_empty_needs_verification() -> None:
    scope = freeze_release_scope()
    evidence = VerifiedEvidenceSet(
        set_hash="a" * 64,
        candidate_id="cand_x",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        results=[],
    )
    evaluation = evaluate_release_gate(evidence, scope)
    assert evaluation.decision == "needs_verification"
    assert evaluation.release_eligible is False
    assert evaluation.published is False


def test_gate_hard_blocker_needs_fix() -> None:
    scope = freeze_release_scope()
    evidence = VerifiedEvidenceSet(
        set_hash="b" * 64,
        candidate_id="cand_y",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        results=[],
    )
    defect = OpenDefect(
        defect_id="def_1",
        severity="hard_blocker",
        category="unauthorized_write",
        title="unauthorized write reproduced",
    )
    evaluation = evaluate_release_gate(evidence, scope, defects=[defect])
    assert evaluation.decision == "needs_fix"


def test_gate_failed_plus_missing_is_needs_fix() -> None:
    from agentforge.contracts.quality import CaseResultView

    scope = freeze_release_scope()
    results = [
        CaseResultView(
            test_case_id="case_fr06",
            requirement_id="FR-06",
            outcome="failed",
            evidence_level="real_product",
            candidate_id="cand_z",
        )
    ]
    evidence = VerifiedEvidenceSet(
        set_hash="d" * 64,
        candidate_id="cand_z",
        scope_hash=scope.scope_hash,
        policy_version="gate-policy-v1",
        results=results,
    )
    evaluation = evaluate_release_gate(evidence, scope)
    assert evaluation.decision == "needs_fix"


def test_engineering_no_tests_collected_fails() -> None:
    result = collect_engineering_results(tests_collected=0, pytest_exit_code=5)
    assert result["ok"] is False
    assert "no_tests_collected" in result["blockers"]


def test_schema_compare_detects_extra(tmp_path: Path) -> None:
    exp = tmp_path / "exp"
    act = tmp_path / "act"
    exp.mkdir()
    act.mkdir()
    (exp / "a.schema.json").write_text("{}", encoding="utf-8")
    (act / "a.schema.json").write_text("{}", encoding="utf-8")
    (act / "b.schema.json").write_text("{}", encoding="utf-8")
    cmp = compare_schema_sets(expected_dir=exp, actual_dir=act)
    assert cmp["ok"] is False
    assert "b.schema.json" in cmp["extra"]


def test_campaign_execute_requires_auth_and_hook(tmp_path: Path) -> None:
    scope = freeze_release_scope()
    cand = freeze_candidate(scope=scope)
    plan = build_campaign_plan(candidate_id=cand.candidate_id, scope=scope)
    with pytest.raises(AuthorizationError):
        authorize_campaign_plan(plan, authorize=False, execute=True)
    plan = authorize_campaign_plan(plan, authorize=True, execute=True)
    assert plan.execute is True
    cases = expand_required_cases(scope)[:1]
    record = start_case_run(
        plan,
        test_case_id=cases[0]["testCaseId"],
        requirement_id=cases[0]["requirementId"],
        client=FormalClient(create_run=None),
        repository=__import__(
            "agentforge.quality.repository", fromlist=["QaRepository"]
        ).QaRepository(root=tmp_path / "qa"),
    )
    assert record["status"] == "blocked"
    assert record["reason"] == "create_run_hook_absent"
