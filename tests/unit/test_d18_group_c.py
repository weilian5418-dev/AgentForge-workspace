"""D18-11～14: evaluation plans/runner/reports and capacity workloads."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentforge.capacity.analysis import analyze_capacity_result
from agentforge.capacity.runner import run_arrival_workload, run_role_concurrency_workload
from agentforge.capacity.workloads import plan_capacity_experiment
from agentforge.cli.main import app
from agentforge.contracts.evaluation import CostRecord
from agentforge.evaluation.authorization import (
    EvaluationAuthError,
    authorize_plan_execution,
)
from agentforge.evaluation.cases import DOC_FIXTURE_HASH, builtin_first_suite, write_doc_fixture
from agentforge.evaluation.plans import freeze_experiment_plan, rehash_plan_body
from agentforge.evaluation.reports import build_experiment_report
from agentforge.evaluation.repository import EvaluationRepository, reset_evaluation_store_for_tests
from agentforge.evaluation.runner import start_experiment_trials, start_trial
from agentforge.evaluation.scoring import assess_trial, record_intervention


@pytest.fixture(autouse=True)
def _reset() -> None:
    reset_evaluation_store_for_tests()
    yield
    reset_evaluation_store_for_tests()


def test_fixture_hash_matches_documentation_sample(tmp_path: Path) -> None:
    path = tmp_path / "doc-python-fix.txt"
    digest = write_doc_fixture(path)
    assert digest == DOC_FIXTURE_HASH
    assert digest == "0e2380520b4d3fb867ad47b0d9bb54dc02f0c509beb334ece055dc6084e68b76"
    sample = Path(__file__).resolve().parents[2] / "samples/d18/fixtures/doc-python-fix.txt"
    assert hashlib.sha256(sample.read_bytes()).hexdigest() == DOC_FIXTURE_HASH


def test_freeze_plan_hash_changes_with_budget_seed() -> None:
    a = freeze_experiment_plan(
        case_ids=["doc-python-fix-v1"], schedule_seed=17, repeats_per_strategy=2
    )
    b = freeze_experiment_plan(
        case_ids=["doc-python-fix-v1"], schedule_seed=99, repeats_per_strategy=2
    )
    assert a.planned_trial_count == 4
    assert a.plan_hash != b.plan_hash
    assert a.execute is False
    assert a.authorization_status == "not_authorized"
    assert rehash_plan_body(a) == a.plan_hash


def test_unauthorized_plan_cannot_start() -> None:
    plan = freeze_experiment_plan(case_ids=["doc-python-fix-v1"])
    repo = EvaluationRepository()
    with pytest.raises(EvaluationAuthError):
        start_trial(repo, plan, trial_key=plan.schedule[0].trial_key)


def test_runner_preserves_blocked_and_does_not_forge_t0() -> None:
    plan = freeze_experiment_plan(
        case_ids=["doc-python-fix-v1", "multi-product-conflict-v1", "builtin-executor-v1"],
        repeats_per_strategy=1,
        strategies=["single"],
    )
    authorized = authorize_plan_execution(
        plan,
        authorization_ack=True,
        budget_ack=True,
        real_product_ack=True,
    )
    repo = EvaluationRepository()
    trials = start_experiment_trials(repo, authorized)
    by_case = {t.case_id: t for t in trials}
    assert by_case["multi-product-conflict-v1"].status == "blocked"
    assert by_case["builtin-executor-v1"].status == "not_run"
    assert by_case["doc-python-fix-v1"].status == "running"
    assert by_case["doc-python-fix-v1"].full_t0_satisfied is False
    assert by_case["doc-python-fix-v1"].run_id is not None


def test_report_keeps_full_denominator_and_unknown_cost() -> None:
    plan = freeze_experiment_plan(case_ids=["doc-python-fix-v1"], repeats_per_strategy=2)
    authorized = authorize_plan_execution(
        plan, authorization_ack=True, budget_ack=True, real_product_ack=True
    )
    repo = EvaluationRepository()
    trials = start_experiment_trials(repo, authorized)
    # Mark one success one failure with unknown cost
    t0 = trials[0].model_copy(
        update={
            "status": "succeeded",
            "wall_clock_seconds": 1.5,
            "cost": CostRecord(
                observed_amount=Decimal("0.00"),
                currency="USD",
                unknown_component_count=2,
            ),
        }
    )
    t1 = trials[1].model_copy(update={"status": "failed", "wall_clock_seconds": 2.0})
    t2 = trials[2].model_copy(update={"status": "blocked"})
    t3 = trials[3].model_copy(update={"status": "not_run"})
    for t in (t0, t1, t2, t3):
        repo.save_trial(t)
    report = build_experiment_report(
        plan=authorized,
        trials=[t0, t1, t2, t3],
        measured=False,
    )
    assert report["plannedTrialCount"] == 4
    assert report["outcomes"]["succeeded"] == 1
    assert report["outcomes"]["failed"] == 1
    assert report["outcomes"]["blocked"] == 1
    assert report["outcomes"]["not_run"] == 1
    assert report["completionRate"] == 0.25
    assert report["cost"]["totalCostKnown"] is False
    assert report["cost"]["unknownComponents"] == 2
    assert report["fullT0Satisfied"] is False


def test_self_score_cannot_pass_independent_review() -> None:
    plan = freeze_experiment_plan(
        case_ids=["doc-python-fix-v1"], repeats_per_strategy=1, strategies=["single"]
    )
    authorized = authorize_plan_execution(
        plan, authorization_ack=True, budget_ack=True, real_product_ack=True
    )
    repo = EvaluationRepository()
    trial = start_trial(repo, authorized, trial_key=plan.schedule[0].trial_key)
    record_intervention(
        repo, trial_key=trial.trial_key, kind="approve_scope", actor_ref="user:test"
    )
    with pytest.raises(ValueError):
        assess_trial(
            repo,
            trial_key=trial.trial_key,
            dimensions={"independent_review": True},
            producer_self_score=True,
        )


def test_capacity_open_loop_and_forbid_fill_disk() -> None:
    with pytest.raises(ValueError):
        plan_capacity_experiment(
            layer="control_plane",
            name="bad",
            abort={"fillSystemDisk": True},
        )
    plan = plan_capacity_experiment(
        layer="control_plane",
        name="synth",
        arrival_rate_per_second=100.0,
        warmup_seconds=0.05,
        stable_seconds=0.1,
        cooldown_seconds=0.02,
    )
    result = run_arrival_workload(plan=plan, request_fn=lambda: (True, 0.001))
    analysis = analyze_capacity_result(result)
    assert result["plannedRequests"] >= result["startedRequests"]
    assert analysis["verifiedBoundary"]["extrapolateToThousandsOfAgents"] is False
    assert analysis["realAgentClaimAllowed"] is False or result["realAgentClaimAllowed"] is False


def test_capacity_concurrency_layer_separate() -> None:
    plan = plan_capacity_experiment(
        layer="real_product",
        name="roles",
        concurrency=2,
        warmup_seconds=0.0,
        stable_seconds=0.05,
        cooldown_seconds=0.0,
    )
    result = run_role_concurrency_workload(plan=plan, role_tick=lambda _slot: (True, 0.002))
    assert result["loadModel"] == "closed_loop_concurrency"
    assert "do not mix" in result["note"]


def test_suite_marks_extensions() -> None:
    suite = builtin_first_suite()
    supports = {c.case_id: c.support for c in suite.cases}
    assert supports["builtin-executor-v1"] == "n_a"
    assert supports["multi-product-conflict-v1"] == "blocked"


def test_eval_cli_plan() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["eval", "plan", "--case", "doc-python-fix-v1", "--json"])
    assert result.exit_code == 0, result.output
    assert "planHash" in result.output or "plan_hash" in result.output
    assert "false" in result.output.lower()
