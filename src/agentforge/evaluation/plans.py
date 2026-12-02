"""Freeze evaluation experiment plans before any trial runs (D18-11)."""

from __future__ import annotations

import hashlib
import json
import random
import uuid
from collections.abc import Iterable

from agentforge.contracts.evaluation import (
    BenchmarkCase,
    BenchmarkSuite,
    EvaluationPlan,
    StrategyKind,
    TrialScheduleEntry,
)
from agentforge.evaluation.cases import builtin_first_suite, validate_case_manifest


def _canonical_hash(payload: dict[str, object]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def assign_trial_schedule(
    *,
    cases: Iterable[BenchmarkCase],
    strategies: list[StrategyKind],
    repeats_per_strategy: int,
    schedule_seed: int,
) -> list[TrialScheduleEntry]:
    entries: list[TrialScheduleEntry] = []
    order_keys: list[tuple[str, StrategyKind, int]] = []
    for case in cases:
        validate_case_manifest(case)
        for strategy in strategies:
            for repeat in range(repeats_per_strategy):
                order_keys.append((case.case_id, strategy, repeat))
    rng = random.Random(schedule_seed)
    rng.shuffle(order_keys)
    for order, (case_id, strategy, repeat) in enumerate(order_keys):
        case = next(c for c in cases if c.case_id == case_id)
        trial_key = f"trial_{case_id}_{strategy}_r{repeat}_{order}"
        entries.append(
            TrialScheduleEntry(
                trial_key=trial_key[:128],
                case_id=case.case_id,
                case_version=case.version,
                strategy=strategy,
                repeat_index=repeat,
                order=order,
            )
        )
    return entries


def freeze_experiment_plan(
    *,
    suite: BenchmarkSuite | None = None,
    case_ids: list[str] | None = None,
    strategies: list[StrategyKind] | None = None,
    repeats_per_strategy: int = 2,
    schedule_seed: int = 17,
    execute: bool = False,
) -> EvaluationPlan:
    suite = suite or builtin_first_suite()
    strategies = strategies or ["single", "team"]
    selected = [c for c in suite.cases if case_ids is None or c.case_id in case_ids]
    if not selected:
        raise ValueError("no cases selected for plan")
    schedule = assign_trial_schedule(
        cases=selected,
        strategies=strategies,
        repeats_per_strategy=repeats_per_strategy,
        schedule_seed=schedule_seed,
    )
    body = {
        "suiteId": suite.suite_id,
        "suiteVersion": suite.suite_version,
        "strategies": strategies,
        "repeatsPerStrategy": repeats_per_strategy,
        "scheduleSeed": schedule_seed,
        "schedule": [e.model_dump(mode="json", by_alias=True) for e in schedule],
        "sameTotalBudgetRequired": True,
        "realProductEvidenceRequired": True,
        "execute": False,
    }
    plan_hash = _canonical_hash(body)
    return EvaluationPlan(
        plan_id="eplan_" + uuid.uuid4().hex,
        plan_hash=plan_hash,
        suite_id=suite.suite_id,
        suite_version=suite.suite_version,
        strategies=strategies,
        repeats_per_strategy=repeats_per_strategy,
        planned_trial_count=len(schedule),
        schedule_seed=schedule_seed,
        schedule=schedule,
        same_total_budget_required=True,
        real_product_evidence_required=True,
        authorization_status="not_authorized",
        execute=False,  # execute requires authorize_plan_execution; ignore caller flag
    )


def rehash_plan_body(plan: EvaluationPlan) -> str:
    body = {
        "suiteId": plan.suite_id,
        "suiteVersion": plan.suite_version,
        "strategies": list(plan.strategies),
        "repeatsPerStrategy": plan.repeats_per_strategy,
        "scheduleSeed": plan.schedule_seed,
        "schedule": [e.model_dump(mode="json", by_alias=True) for e in plan.schedule],
        "sameTotalBudgetRequired": plan.same_total_budget_required,
        "realProductEvidenceRequired": plan.real_product_evidence_required,
        "execute": False,
    }
    return _canonical_hash(body)
