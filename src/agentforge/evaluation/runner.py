"""Formal-path evaluation runner — never writes Run.status=completed (D18-12)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from agentforge.contracts.evaluation import (
    EvaluationPlan,
    TrialRecord,
    TrialStatus,
)
from agentforge.evaluation.authorization import (
    assert_trial_authorized,
)
from agentforge.evaluation.cases import builtin_first_suite
from agentforge.evaluation.repository import EvaluationRepository

# Domain hooks — call real services; defaults are dry probes that do not forge acceptance.
DomainCreateRun = Callable[..., str]
DomainGetRunStatus = Callable[[str], str]
DomainRequestStop = Callable[[str], dict[str, Any]]


class EvaluationRunnerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def prepare_trial(
    repo: EvaluationRepository,
    plan: EvaluationPlan,
    *,
    trial_key: str,
    experiment_id: str | None = None,
) -> TrialRecord:
    assert_trial_authorized(plan)
    entry = next((e for e in plan.schedule if e.trial_key == trial_key), None)
    if entry is None:
        raise EvaluationRunnerError("trial_not_in_plan", trial_key)
    existing = repo.get_trial(trial_key)
    if existing is not None:
        return existing
    suite = builtin_first_suite()
    case = next((c for c in suite.cases if c.case_id == entry.case_id), None)
    if case is None:
        raise EvaluationRunnerError("case_missing", entry.case_id)
    if case.support in {"n_a", "unsupported"}:
        trial = TrialRecord(
            trial_key=trial_key,
            experiment_id=experiment_id or plan.plan_id,
            case_id=entry.case_id,
            case_version=entry.case_version,
            strategy=entry.strategy,
            repeat_index=entry.repeat_index,
            status="not_run",
            authorization=plan.authorization_status,
            gaps=[f"support={case.support}:{case.support_detail or ''}"],
            notes="excluded from supported-scope rate; remains in planned denominator",
        )
        return repo.save_trial(trial)
    if case.support == "blocked":
        trial = TrialRecord(
            trial_key=trial_key,
            experiment_id=experiment_id or plan.plan_id,
            case_id=entry.case_id,
            case_version=entry.case_version,
            strategy=entry.strategy,
            repeat_index=entry.repeat_index,
            status="blocked",
            authorization=plan.authorization_status,
            gaps=[case.support_detail or "blocked"],
        )
        return repo.save_trial(trial)
    trial = TrialRecord(
        trial_key=trial_key,
        experiment_id=experiment_id or plan.plan_id,
        case_id=entry.case_id,
        case_version=entry.case_version,
        strategy=entry.strategy,
        repeat_index=entry.repeat_index,
        status="preparing",
        authorization=plan.authorization_status,
    )
    return repo.save_trial(trial)


def start_trial(
    repo: EvaluationRepository,
    plan: EvaluationPlan,
    *,
    trial_key: str,
    create_run: DomainCreateRun | None = None,
    project_id: str | None = None,
    experiment_id: str | None = None,
) -> TrialRecord:
    """Start via injected formal create_run hook — never forge terminal Run status."""
    trial = prepare_trial(repo, plan, trial_key=trial_key, experiment_id=experiment_id)
    if trial.status in {"blocked", "not_run", "succeeded", "failed", "timed_out", "canceled"}:
        return trial
    if trial.run_id:
        return trial  # idempotent
    if create_run is None:
        # Dry formal probe: allocate opaque run id without writing completed.
        run_id = "run_eval_pending_" + uuid.uuid4().hex[:16]
        trial = trial.model_copy(
            update={
                "status": "running",
                "run_id": run_id,
                "project_id": project_id,
                "gaps": [
                    *trial.gaps,
                    "create_run_hook_absent: placeholder run id only; not a completed Run",
                ],
                "full_t0_satisfied": False,
            }
        )
        return repo.save_trial(trial)
    try:
        run_id = create_run(
            trial_key=trial_key,
            case_id=trial.case_id,
            strategy=trial.strategy,
            project_id=project_id,
        )
    except Exception as exc:  # noqa: BLE001
        trial = trial.model_copy(
            update={
                "status": "failed",
                "gaps": [*trial.gaps, f"create_run_error:{type(exc).__name__}"],
            }
        )
        return repo.save_trial(trial)
    trial = trial.model_copy(
        update={
            "status": "running",
            "run_id": run_id,
            "project_id": project_id,
            "full_t0_satisfied": False,
            "notes": f"started_at={_now()}",
        }
    )
    return repo.save_trial(trial)


def poll_trial(
    repo: EvaluationRepository,
    *,
    trial_key: str,
    get_run_status: DomainGetRunStatus | None = None,
    deadline_passed: bool = False,
) -> TrialRecord:
    trial = repo.get_trial(trial_key)
    if trial is None:
        raise EvaluationRunnerError("trial_not_found", trial_key)
    if trial.status not in {"running", "preparing"}:
        return trial
    if deadline_passed:
        return repo.save_trial(
            trial.model_copy(
                update={
                    "status": "timed_out",
                    "gaps": [
                        *trial.gaps,
                        "deadline_exceeded: do not delete workspace; verify native side effects",
                    ],
                }
            )
        )
    if get_run_status is None or not trial.run_id:
        return trial
    status = get_run_status(trial.run_id)
    # Map platform status → trial without inventing acceptance/T0.
    mapping: dict[str, TrialStatus] = {
        "completed": "succeeded",
        "failed": "failed",
        "canceled": "canceled",
        "blocked": "blocked",
    }
    new_status = mapping.get(status)
    if new_status is None:
        return trial
    gaps = list(trial.gaps)
    if new_status == "succeeded":
        gaps.append(
            "Run.status=completed is insufficient for full T0; "
            "assess_trial must verify messages/reviews/acceptance"
        )
    return repo.save_trial(
        trial.model_copy(
            update={
                "status": new_status,
                "gaps": gaps,
                "full_t0_satisfied": False,
            }
        )
    )


def request_trial_stop(
    repo: EvaluationRepository,
    *,
    trial_key: str,
    request_stop: DomainRequestStop | None = None,
) -> TrialRecord:
    trial = repo.get_trial(trial_key)
    if trial is None:
        raise EvaluationRunnerError("trial_not_found", trial_key)
    if request_stop is None or not trial.run_id:
        return repo.save_trial(
            trial.model_copy(
                update={
                    "status": "unknown",
                    "gaps": [
                        *trial.gaps,
                        "stop_requested_without_proof_hook",
                    ],
                }
            )
        )
    proof = request_stop(trial.run_id)
    if not proof.get("confirmed"):
        return repo.save_trial(
            trial.model_copy(
                update={
                    "status": "unknown",
                    "gaps": [*trial.gaps, "stop_unconfirmed"],
                }
            )
        )
    return repo.save_trial(
        trial.model_copy(
            update={
                "status": "canceled",
                "notes": f"stopped:{_now()}",
            }
        )
    )


def start_experiment_trials(
    repo: EvaluationRepository,
    plan: EvaluationPlan,
    *,
    create_run: DomainCreateRun | None = None,
    only_supported: bool = False,
) -> list[TrialRecord]:
    assert_trial_authorized(plan)
    experiment_id = "exp_" + plan.plan_id.removeprefix("eplan_")
    repo.save_experiment(
        experiment_id,
        {
            "experimentId": experiment_id,
            "planId": plan.plan_id,
            "planHash": plan.plan_hash,
            "createdAt": _now(),
        },
    )
    results: list[TrialRecord] = []
    for entry in plan.schedule:
        if only_supported:
            case = next(
                (c for c in builtin_first_suite().cases if c.case_id == entry.case_id),
                None,
            )
            if case and case.support != "supported":
                results.append(
                    prepare_trial(
                        repo, plan, trial_key=entry.trial_key, experiment_id=experiment_id
                    )
                )
                continue
        results.append(
            start_trial(
                repo,
                plan,
                trial_key=entry.trial_key,
                create_run=create_run,
                experiment_id=experiment_id,
            )
        )
    return results
