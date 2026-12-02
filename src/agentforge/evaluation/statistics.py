"""Experiment statistics with full planned denominator (D18-13)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from agentforge.contracts.evaluation import StrategyKind, TrialRecord, TrialStatus


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * 0.95
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def summarize_costs(trials: Sequence[TrialRecord]) -> dict[str, Any]:
    currencies: set[str] = set()
    observed = Decimal("0")
    unknown = 0
    known_any = False
    for trial in trials:
        cost = trial.cost
        unknown += cost.unknown_component_count
        if cost.currency:
            currencies.add(cost.currency)
        if cost.observed_amount is not None:
            known_any = True
            # Do not sum across currencies without FX source
            if len(currencies) <= 1:
                observed += cost.observed_amount
    if len(currencies) > 1:
        return {
            "observedAmount": None,
            "currency": None,
            "unknownComponents": unknown,
            "totalCostKnown": False,
            "detail": "mixed_currencies_not_summed_without_fx",
        }
    return {
        "observedAmount": str(observed)
        if known_any and unknown == 0 and len(currencies) == 1
        else (str(observed) if known_any else "0.00"),
        "currency": next(iter(currencies)) if len(currencies) == 1 else None,
        "unknownComponents": unknown,
        "totalCostKnown": known_any and unknown == 0 and len(currencies) <= 1,
        "detail": None
        if known_any and unknown == 0
        else "unknown_components_prevent_total_cost_claim",
    }


def summarize_experiment(
    *,
    planned_trial_count: int,
    trials: Sequence[TrialRecord],
) -> dict[str, Any]:
    counts: Counter[TrialStatus] = Counter()
    for trial in trials:
        counts[trial.status] += 1
    # Include planned-but-missing as not_run
    missing = planned_trial_count - len(trials)
    if missing > 0:
        counts["not_run"] += missing

    outcomes = {
        "succeeded": counts["succeeded"],
        "failed": counts["failed"],
        "blocked": counts["blocked"],
        "timed_out": counts["timed_out"],
        "unknown": counts["unknown"],
        "canceled": counts["canceled"],
        "invalid": counts["invalid"],
        "not_run": counts["not_run"] + counts["planned"] + counts["preparing"] + counts["running"],
    }
    # running/preparing still open — keep in not_run-ish bucket for completion rate denom clarity
    denom = planned_trial_count
    completion_rate = outcomes["succeeded"] / denom if denom else 0.0

    latencies = [t.wall_clock_seconds for t in trials if t.wall_clock_seconds is not None]
    # Do not sum parallel phase spans as wall clock
    return {
        "plannedTrialCount": planned_trial_count,
        "recordedTrialCount": len(trials),
        "outcomes": outcomes,
        "completionRate": completion_rate,
        "supportedScopeSuccessRate": None,  # filled by compare if exclusions provided
        "latency": {
            "sampleCount": len(latencies),
            "medianSeconds": _median(latencies),
            "p95Seconds": _p95(latencies),
            "method": "raw_sample_quantile" if latencies else "not_measured",
        },
        "cost": summarize_costs(trials),
        "fullT0SatisfiedCount": sum(1 for t in trials if t.full_t0_satisfied),
        "manualInterventionCount": sum(len(t.interventions) for t in trials),
        "note": "denominator is planned trials; blocked/unknown retained",
    }


def compare_strategies(
    trials: Sequence[TrialRecord],
    *,
    planned_per_strategy: dict[str, int] | dict[StrategyKind, int],
) -> dict[str, Any]:
    by: dict[str, list[TrialRecord]] = {}
    for trial in trials:
        by.setdefault(trial.strategy, []).append(trial)
    out: dict[str, Any] = {}
    for strategy, planned in planned_per_strategy.items():
        summary = summarize_experiment(planned_trial_count=planned, trials=by.get(strategy, []))
        out[strategy] = summary
    out["causalClaim"] = (
        "descriptive_only — configuration differences may confound strategy effects"
    )
    out["statisticalSignificance"] = "not_claimed_for_small_n"
    return out
