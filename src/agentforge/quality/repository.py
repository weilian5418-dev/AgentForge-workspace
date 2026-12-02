"""QA campaign persistence — file-backed with optional DB rows (D20-07)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agentforge.contracts.quality import CampaignPlan, ReleaseGateEvaluation
from agentforge.core.config import Settings


class QaRepository:
    def __init__(self, settings: Settings | None = None, *, root: Path | None = None) -> None:
        self.settings = settings or Settings()
        self.root = root or (self.settings.state_dir / "runtime" / "qa")
        self.root.mkdir(parents=True, exist_ok=True)

    def save_plan(self, plan: CampaignPlan) -> Path:
        path = self.root / f"{plan.plan_id}.plan.json"
        path.write_text(
            json.dumps(plan.model_dump(mode="json", by_alias=True), indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    def load_plan(self, plan_id: str) -> CampaignPlan | None:
        path = self.root / f"{plan_id}.plan.json"
        if not path.is_file():
            return None
        return CampaignPlan.model_validate(json.loads(path.read_text(encoding="utf-8")))

    def save_gate(self, evaluation: ReleaseGateEvaluation) -> Path:
        path = self.root / f"{evaluation.evaluation_id}.gate.json"
        path.write_text(
            json.dumps(evaluation.model_dump(mode="json", by_alias=True), indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    def save_case_run(self, case_run: dict[str, Any]) -> Path:
        case_id = case_run.get("caseRunId") or case_run.get("testCaseId") or "unknown"
        path = self.root / f"{case_id}.case.json"
        path.write_text(json.dumps(case_run, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path
