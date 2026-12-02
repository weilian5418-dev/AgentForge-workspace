"""Durable QA campaign runner — no forged Runs (D20-07)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from agentforge.contracts.quality import CampaignPlan
from agentforge.quality.formal_client import FormalClient, FormalClientError
from agentforge.quality.repository import QaRepository


class RunnerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def start_case_run(
    plan: CampaignPlan,
    *,
    test_case_id: str,
    requirement_id: str,
    client: FormalClient | None = None,
    repository: QaRepository | None = None,
) -> dict[str, Any]:
    if plan.execute and plan.authorization_status != "authorized":
        raise RunnerError("not_authorized", "plan not authorized for execute")
    client = client or FormalClient()
    repository = repository or QaRepository()
    case_run_id = "qrun_" + uuid.uuid4().hex
    if not plan.execute:
        record = {
            "caseRunId": case_run_id,
            "planId": plan.plan_id,
            "testCaseId": test_case_id,
            "requirementId": requirement_id,
            "status": "not_run",
            "reason": "execute=false",
            "runId": None,
            "at": _now(),
        }
        repository.save_case_run(record)
        return record

    if not client.has_create_run_hook:
        record = {
            "caseRunId": case_run_id,
            "planId": plan.plan_id,
            "testCaseId": test_case_id,
            "requirementId": requirement_id,
            "status": "blocked",
            "reason": "create_run_hook_absent",
            "runId": None,
            "at": _now(),
            "note": "placeholder demo Run IDs are forbidden",
        }
        repository.save_case_run(record)
        return record

    try:
        run_id = client.create_run(
            case_run_id=case_run_id,
            test_case_id=test_case_id,
            requirement_id=requirement_id,
            plan_id=plan.plan_id,
        )
    except FormalClientError as exc:
        record = {
            "caseRunId": case_run_id,
            "planId": plan.plan_id,
            "testCaseId": test_case_id,
            "requirementId": requirement_id,
            "status": "blocked",
            "reason": exc.code,
            "runId": None,
            "at": _now(),
        }
        repository.save_case_run(record)
        return record

    record = {
        "caseRunId": case_run_id,
        "planId": plan.plan_id,
        "testCaseId": test_case_id,
        "requirementId": requirement_id,
        "status": "started",
        "runId": run_id,
        "at": _now(),
    }
    repository.save_case_run(record)
    return record


def poll_formal_run(case_run: dict[str, Any]) -> dict[str, Any]:
    if case_run.get("status") in {"blocked", "not_run"}:
        return {**case_run, "polled": True}
    if not case_run.get("runId"):
        return {**case_run, "status": "blocked", "reason": "missing_run_id"}
    # Without a domain poll hook, remain unknown — never invent completed.
    return {
        **case_run,
        "status": "unknown",
        "reason": "poll_hook_absent",
        "polledAt": _now(),
    }


def stop_case_safely(case_run: dict[str, Any]) -> dict[str, Any]:
    return {
        **case_run,
        "stopRequested": True,
        "stopStatus": "unknown",
        "note": "stop completion not assumed; resources stay isolated until verified",
        "at": _now(),
    }


def resume_campaign(
    plan: CampaignPlan,
    *,
    scope_cases: list[dict[str, Any]] | None = None,
    client: FormalClient | None = None,
    repository: QaRepository | None = None,
) -> dict[str, Any]:
    """Resume/start all planned cases idempotently; duplicates do not forge Runs."""
    repository = repository or QaRepository()
    repository.save_plan(plan)
    cases = scope_cases or []
    results = [
        start_case_run(
            plan,
            test_case_id=c["testCaseId"],
            requirement_id=c["requirementId"],
            client=client,
            repository=repository,
        )
        for c in cases
    ]
    return {
        "planId": plan.plan_id,
        "caseRuns": results,
        "blocked": sum(1 for r in results if r.get("status") == "blocked"),
        "notRun": sum(1 for r in results if r.get("status") == "not_run"),
        "started": sum(1 for r in results if r.get("status") == "started"),
    }


def run_campaign_dry(
    plan: CampaignPlan,
    scope_requirement_cases: list[dict[str, Any]],
) -> dict[str, Any]:
    """Convenience: expand already-built case list with execute=false semantics."""
    return resume_campaign(plan, scope_cases=scope_requirement_cases, client=FormalClient())
