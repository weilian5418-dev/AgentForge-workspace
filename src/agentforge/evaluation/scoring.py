"""Trial assessment and manual interventions (D18-13)."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from agentforge.contracts.evaluation import ManualIntervention, TrialRecord
from agentforge.evaluation.repository import EvaluationRepository

Dimension = Literal[
    "technical_correctness",
    "contract_compliance",
    "permission_safety",
    "stop_recovery",
    "independent_review",
    "user_acceptance",
]


def record_intervention(
    repo: EvaluationRepository,
    *,
    trial_key: str,
    kind: str,
    actor_ref: str,
    detail: str | None = None,
    scripted: bool = False,
    started_at: str | None = None,
    ended_at: str | None = None,
) -> TrialRecord:
    trial = repo.get_trial(trial_key)
    if trial is None:
        raise KeyError(trial_key)
    item = ManualIntervention(
        intervention_id="mint_" + uuid.uuid4().hex,
        kind=kind,
        actor_ref=actor_ref,
        detail=detail,
        scripted=scripted,
        started_at=started_at,
        ended_at=ended_at,
    )
    interventions = [*trial.interventions, item]
    return repo.save_trial(trial.model_copy(update={"interventions": interventions}))


def assess_trial(
    repo: EvaluationRepository,
    *,
    trial_key: str,
    dimensions: dict[Dimension, bool | None],
    producer_self_score: bool = False,
    model_judge_enabled: bool = False,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assess without overwriting prior versions; self-score ≠ independent review."""
    trial = repo.get_trial(trial_key)
    if trial is None:
        raise KeyError(trial_key)
    evidence = evidence or {}
    gaps = list(trial.gaps)
    if producer_self_score and dimensions.get("independent_review") is True:
        raise ValueError("producer self-score cannot satisfy independent_review")
    if model_judge_enabled:
        gaps.append("model_judge_requires_explicit_gateway_grant — not auto-invoked here")
    # Run.completed alone is not full T0
    full_t0 = False
    required = ("acceptance", "messages", "reviews")
    if all(evidence.get(k) for k in required) and trial.status == "succeeded":
        full_t0 = True
    else:
        if trial.status == "succeeded":
            gaps.append("assessment: succeeded without complete T0 evidence bundle")

    assessment = {
        "trialKey": trial_key,
        "dimensions": dimensions,
        "producerSelfScore": producer_self_score,
        "modelJudgeEnabled": model_judge_enabled,
        "fullT0Satisfied": full_t0,
        "gaps": gaps,
        "revision": 1,
        "note": "new assessments append revisions; do not overwrite prior judgments",
    }
    repo.save_trial(trial.model_copy(update={"gaps": gaps, "full_t0_satisfied": full_t0}))
    return assessment
