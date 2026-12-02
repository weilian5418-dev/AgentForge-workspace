"""D20 Group C: matrix coverage, documents/tools/builtin, ops evidence."""

from __future__ import annotations

from agentforge.quality.matrix import (
    audit_matrix_coverage,
    expand_required_matrix,
    run_fault_matrix,
)
from agentforge.quality.scenarios.builtin import verify_enabled_builtin_profile
from agentforge.quality.scenarios.documents import (
    verify_markdown_delivery,
    verify_pptx_pages,
)
from agentforge.quality.scenarios.retrieval import verify_authorized_context_handoff
from agentforge.quality.scenarios.templates import verify_template_reuse
from agentforge.quality.scenarios.tools import verify_mcp_target_call
from agentforge.quality.scope import freeze_release_scope
from agentforge.quality.verifiers import (
    verify_backup_restore_drill,
    verify_performance_goals,
    verify_runtime_support,
)


def test_matrix_keeps_not_run_in_denominator() -> None:
    scope = freeze_release_scope()
    matrix = expand_required_matrix(
        scope, product_ids=["prod_a", "prod_b"], environment_ids=["win"]
    )
    assert matrix["denominator"] > 0
    assert all(c["status"] == "not_run" for c in matrix["cells"])
    required_cells = [c for c in matrix["cells"] if c.get("required")]
    audit = audit_matrix_coverage(scope, matrix=matrix, executed_cell_ids=set())
    assert audit["ok"] is False
    assert len(audit["missingCellIds"]) == len(required_cells)
    # Disabled optional (e.g. BE-13) stays in denominator but is not a required gap
    assert matrix["denominator"] >= len(required_cells)


def test_fault_matrix_execute_false() -> None:
    scope = freeze_release_scope()
    result = run_fault_matrix(scope, execute=False)
    assert result["status"] == "not_run"
    assert "execute=false" in result["blockers"]


def test_fault_matrix_all_mock_rejected() -> None:
    scope = freeze_release_scope()
    result = run_fault_matrix(scope, execute=True, all_mock=True)
    assert result["ok"] is False
    assert "all_mock_insufficient_for_real_faults" in result["blockers"]


def test_fault_gaps_for_missing_outcomes() -> None:
    scope = freeze_release_scope()
    result = run_fault_matrix(scope, execute=True, outcomes={"F-01": "passed"})
    assert result["ok"] is False
    assert any(b.startswith("fault_gap:F-02") for b in result["blockers"])


def test_pptx_text_extraction_not_visual() -> None:
    result = verify_pptx_pages(
        {
            "packagePresent": True,
            "pageCount": 3,
            "profileFrozen": True,
            "fontEvidence": True,
            "fullPageRenderEvidence": True,
            "visualReviewBound": True,
            "textExtractionOnlyPass": True,
        }
    )
    assert result["ok"] is False
    assert "text_extraction_not_visual_pass" in result["blockers"]


def test_pptx_cannot_na_because_t0_unused() -> None:
    result = verify_pptx_pages(
        {
            "packagePresent": True,
            "pageCount": 1,
            "profileFrozen": True,
            "fontEvidence": True,
            "fullPageRenderEvidence": True,
            "visualReviewBound": True,
            "naBecauseT0Unused": True,
        }
    )
    assert "fr10_cannot_na_because_t0_unused" in result["blockers"]


def test_markdown_external_links_honesty() -> None:
    result = verify_markdown_delivery(
        {
            "artifactPresent": True,
            "sourceRefsPresent": True,
            "externalLinksStatus": "not_run",
            "claimedNetworkPass": True,
        }
    )
    assert result["ok"] is False


def test_template_blocks_old_grant_inheritance() -> None:
    result = verify_template_reuse(
        {
            "v3Document": True,
            "contentHash": "a" * 64,
            "crossEnvironmentReuse": True,
            "reauthorized": True,
            "oldGrantInherited": True,
        }
    )
    assert "old_grant_inherited" in result["blockers"]


def test_retrieval_handoff_requires_current_scope() -> None:
    result = verify_authorized_context_handoff(
        {
            "httpHit": True,
            "crossProcessFragment": True,
            "currentScopeBound": False,
        }
    )
    assert result["ok"] is False


def test_mcp_not_second_product() -> None:
    result = verify_mcp_target_call(
        {
            "evidenceLevel": "real_target_service",
            "authorizedTarget": True,
            "actualCallObserved": True,
            "countsAsSecondProduct": True,
        }
    )
    assert "mcp_is_not_second_product" in result["blockers"]


def test_fixture_cannot_claim_real_target() -> None:
    result = verify_mcp_target_call(
        {
            "evidenceLevel": "protocol_fixture",
            "claimedRealTargetService": True,
        }
    )
    assert "fixture_claimed_as_real_target" in result["blockers"]


def test_builtin_disabled_is_na() -> None:
    result = verify_enabled_builtin_profile(scope_disabled=True, evidence={"outcome": "n_a"})
    assert result["ok"] is True
    assert result["status"] == "optional_n_a"


def test_builtin_enabled_requires_measurement() -> None:
    result = verify_enabled_builtin_profile(scope_disabled=False, evidence={"outcome": "n_a"})
    assert result["ok"] is False
    assert "enabled_builtin_cannot_na_without_measurement" in result["blockers"]


def test_performance_unmeasured_p95() -> None:
    result = verify_performance_goals(
        {
            "measured": True,
            "trialDenominator": 10,
            "trialsExecuted": 10,
            "p95Seconds": None,
            "claimedLatencyPass": True,
        }
    )
    assert "p95_unmeasured_claimed_pass" in result["blockers"]


def test_incomplete_trial_denominator() -> None:
    result = verify_performance_goals(
        {"measured": True, "trialDenominator": 5, "trialsExecuted": 2}
    )
    assert "incomplete_trial_denominator" in result["blockers"]


def test_drill_unmeasured_rejected() -> None:
    result = verify_backup_restore_drill(
        {
            "isolatedTarget": True,
            "authorizeRestore": True,
            "measured": False,
            "rpoMeasured": False,
            "rtoMeasured": False,
            "status": "not_measured",
        }
    )
    assert result["ok"] is False
    assert "drill_unmeasured" in result["blockers"]


def test_runtime_api_alive_not_fullstack() -> None:
    result = verify_runtime_support(
        {
            "apiAliveOnly": True,
            "claimedFullStackReady": True,
            "alembicHeadMatch": True,
        }
    )
    assert "api_alive_not_fullstack" in result["blockers"]
