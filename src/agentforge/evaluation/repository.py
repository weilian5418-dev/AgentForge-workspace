"""In-process + state_dir persistence for evaluation experiments (D18-12)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from agentforge.contracts.evaluation import EvaluationPlan, TrialRecord

_LOCK = threading.Lock()
_PLANS: dict[str, dict[str, Any]] = {}
_TRIALS: dict[str, dict[str, Any]] = {}  # trial_key -> record
_EXPERIMENTS: dict[str, dict[str, Any]] = {}


class EvaluationRepository:
    def __init__(self, state_dir: Path | None = None) -> None:
        self.state_dir = Path(state_dir) if state_dir else None

    def save_plan(self, plan: EvaluationPlan) -> EvaluationPlan:
        payload = plan.model_dump(mode="json", by_alias=True)
        with _LOCK:
            _PLANS[plan.plan_id] = payload
        self._write("plans", plan.plan_id, payload)
        return plan

    def get_plan(self, plan_id: str) -> EvaluationPlan | None:
        with _LOCK:
            raw = _PLANS.get(plan_id)
        if raw is None and self.state_dir:
            raw = self._read("plans", plan_id)
            if raw:
                with _LOCK:
                    _PLANS[plan_id] = raw
        return EvaluationPlan.model_validate(raw) if raw else None

    def save_trial(self, trial: TrialRecord) -> TrialRecord:
        payload = trial.model_dump(mode="json", by_alias=True)
        with _LOCK:
            existing = _TRIALS.get(trial.trial_key)
            if existing and existing.get("status") not in {
                "planned",
                "preparing",
                "running",
                "not_run",
            }:
                # Idempotent: do not overwrite terminal trials via duplicate dispatch
                if existing.get("runId") and trial.run_id and existing["runId"] != trial.run_id:
                    raise ValueError("duplicate trial dispatch would create second run")
            _TRIALS[trial.trial_key] = payload
        self._write("trials", trial.trial_key, payload)
        return trial

    def get_trial(self, trial_key: str) -> TrialRecord | None:
        with _LOCK:
            raw = _TRIALS.get(trial_key)
        if raw is None and self.state_dir:
            raw = self._read("trials", trial_key)
        return TrialRecord.model_validate(raw) if raw else None

    def list_trials(self, experiment_id: str) -> list[TrialRecord]:
        with _LOCK:
            rows = [v for v in _TRIALS.values() if v.get("experimentId") == experiment_id]
        return [TrialRecord.model_validate(r) for r in rows]

    def save_experiment(self, experiment_id: str, payload: dict[str, Any]) -> None:
        with _LOCK:
            _EXPERIMENTS[experiment_id] = payload
        self._write("experiments", experiment_id, payload)

    def get_experiment(self, experiment_id: str) -> dict[str, Any] | None:
        with _LOCK:
            raw = _EXPERIMENTS.get(experiment_id)
        if raw is None and self.state_dir:
            raw = self._read("experiments", experiment_id)
        return raw

    def _dir(self, kind: str) -> Path:
        assert self.state_dir is not None
        path = self.state_dir / "evaluation" / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _write(self, kind: str, key: str, payload: dict[str, Any]) -> None:
        if self.state_dir is None:
            return
        path = self._dir(kind) / f"{key}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)

    def _read(self, kind: str, key: str) -> dict[str, Any] | None:
        if self.state_dir is None:
            return None
        path = self.state_dir / "evaluation" / kind / f"{key}.json"
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None


def reset_evaluation_store_for_tests() -> None:
    with _LOCK:
        _PLANS.clear()
        _TRIALS.clear()
        _EXPERIMENTS.clear()
