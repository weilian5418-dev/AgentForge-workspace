"""Fixed-denominator evaluation reports (D18-13)."""

from __future__ import annotations

from typing import Any

from agentforge.contracts.evaluation import EvaluationPlan, TrialRecord
from agentforge.evaluation.cases import case_support_matrix
from agentforge.evaluation.statistics import compare_strategies, summarize_experiment


def build_experiment_report(
    *,
    plan: EvaluationPlan,
    trials: list[TrialRecord],
    measured: bool = False,
    source: str = "agentforge_evaluation",
) -> dict[str, Any]:
    summary = summarize_experiment(
        planned_trial_count=plan.planned_trial_count,
        trials=trials,
    )
    per_strategy_planned = {
        s: sum(1 for e in plan.schedule if e.strategy == s) for s in plan.strategies
    }
    comparison = compare_strategies(trials, planned_per_strategy=per_strategy_planned)
    # Supported-scope rate (optional) with exclusions disclosed
    supported_keys = {
        e.trial_key
        for e in plan.schedule
        if not any(
            t.trial_key == e.trial_key and t.status in {"blocked", "not_run"} for t in trials
        )
    }
    supported_trials = [
        t for t in trials if t.trial_key in supported_keys and t.status == "succeeded"
    ]
    supported_denom = sum(
        1
        for t in trials
        if t.status not in {"blocked", "not_run"}
        or t.trial_key in {x.trial_key for x in trials if x.status not in {"blocked", "not_run"}}
    )
    # Clearer: trials that were actually attempted (not blocked/not_run)
    attempted = [t for t in trials if t.status not in {"blocked", "not_run", "planned"}]
    supported_rate = (
        sum(1 for t in attempted if t.status == "succeeded") / len(attempted) if attempted else None
    )
    return {
        "source": source,
        "measured": measured,
        "planId": plan.plan_id,
        "planHash": plan.plan_hash,
        "suiteId": plan.suite_id,
        "suiteVersion": plan.suite_version,
        "authorizationStatus": plan.authorization_status,
        "plannedTrialCount": plan.planned_trial_count,
        "outcomes": summary["outcomes"],
        "completionRate": summary["completionRate"],
        "supportedScopeSuccessRate": supported_rate,
        "supportedScopeExclusionReason": (
            "blocked/not_run retained in planned denominator; "
            "supportedScopeSuccessRate uses attempted trials only and must not replace completionRate"
        ),
        "latency": summary["latency"],
        "cost": summary["cost"],
        "strategyComparison": comparison,
        "supportMatrix": case_support_matrix(),
        "trials": [t.model_dump(mode="json", by_alias=True) for t in trials],
        "fullT0Satisfied": False,
        "note": (
            "example/unmeasured reports must not enter release evidence; "
            "small-n results are descriptive only"
        ),
        # silence unused
        "_supportedTrialsCount": len(supported_trials),
        "_supportedDenomHint": supported_denom,
    }
