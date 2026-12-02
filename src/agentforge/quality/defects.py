"""Defect open / fix-candidate binding / impact retest / closure (D20-17)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from agentforge.contracts.quality import OpenDefect
from agentforge.quality.policy import HARD_BLOCKER_CATEGORIES

DefectSeverity = Literal["hard_blocker", "p1", "p2", "known_issue"]


class DefectError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def open_defect(
    *,
    severity: DefectSeverity,
    category: str,
    title: str,
    candidate_id: str | None = None,
) -> OpenDefect:
    _ = candidate_id
    if severity == "p2" and category in HARD_BLOCKER_CATEGORIES:
        raise DefectError(
            "cannot_downgrade_hard_blocker",
            f"category {category} cannot open as p2 — use hard_blocker/p1",
        )
    return OpenDefect(
        defect_id="def_" + uuid.uuid4().hex,
        severity=severity,
        category=category,
        title=title,
        closed=False,
    )


def bind_fix_candidate(
    defect: OpenDefect,
    *,
    fix_candidate_id: str,
    fix_wheel_sha256: str | None = None,
    fix_source_commit: str | None = None,
    original_candidate_id: str | None = None,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not fix_candidate_id:
        blockers.append("missing_fix_candidate")
    if original_candidate_id and fix_candidate_id == original_candidate_id:
        blockers.append("fix_candidate_same_as_broken")
    if defect.closed:
        blockers.append("defect_already_closed")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "defectId": defect.defect_id,
        "fixCandidateId": fix_candidate_id,
        "fixWheelSha256": fix_wheel_sha256,
        "fixSourceCommit": fix_source_commit,
        "boundAt": _now(),
    }


def plan_impacted_retest(
    defect: OpenDefect,
    *,
    original_negative_case_ids: list[str],
    positive_case_ids: list[str] | None = None,
    impacted_requirement_ids: list[str] | None = None,
) -> dict[str, Any]:
    if not original_negative_case_ids:
        raise DefectError("missing_negative_cases", "closure requires original failing cases")
    cases = [
        {"testCaseId": cid, "kind": "original_negative", "required": True}
        for cid in original_negative_case_ids
    ]
    for cid in positive_case_ids or []:
        cases.append({"testCaseId": cid, "kind": "legitimate_positive", "required": True})
    for rid in impacted_requirement_ids or []:
        cases.append(
            {
                "testCaseId": f"case_impact_{rid}",
                "kind": "impact_retest",
                "requirementId": rid,
                "required": True,
            }
        )
    return {
        "defectId": defect.defect_id,
        "cases": cases,
        "denominator": len(cases),
        "note": "all listed cases must re-run on the fix candidate — no cherry-pick best-of",
    }


def verify_defect_closure(
    defect: OpenDefect,
    *,
    fix_binding: dict[str, Any],
    retest_plan: dict[str, Any],
    retest_results: list[dict[str, Any]],
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Close only when fix candidate retests pass; reject stale/old-wheel/P1 rename tricks."""
    evidence = evidence or {}
    blockers: list[str] = []
    if not fix_binding.get("ok"):
        blockers.extend(fix_binding.get("blockers") or ["fix_binding_invalid"])
    if evidence.get("usedOldWheel") is True:
        blockers.append("old_wheel_cannot_close")
    if evidence.get("usedOldCommit") is True:
        blockers.append("old_commit_cannot_close")
    if evidence.get("parameterMirrorOnly") is True:
        blockers.append("parameter_mirror_not_fix")
    if evidence.get("p1RenamedToP2") is True:
        blockers.append("p1_rename_rejected")
    if evidence.get("bestOfCherryPick") is True:
        blockers.append("best_of_cherry_pick_rejected")
    if evidence.get("silentScopeShrink") is True:
        blockers.append("silent_scope_shrink_rejected")
    if evidence.get("staleEvidence") is True:
        blockers.append("stale_evidence")
    if evidence.get("newFailureOnFixCandidate") is True:
        blockers.append("new_failure_on_fix_candidate")
    if defect.category in HARD_BLOCKER_CATEGORIES and evidence.get("riskAccepted") is True:
        blockers.append("hard_blocker_cannot_risk_accept")

    by_id = {r.get("testCaseId"): r for r in retest_results}
    for case in retest_plan.get("cases") or []:
        cid = case["testCaseId"]
        row = by_id.get(cid)
        if row is None:
            blockers.append(f"retest_missing:{cid}")
            continue
        if row.get("outcome") != "passed":
            blockers.append(f"retest_not_passed:{cid}:{row.get('outcome')}")
        if row.get("candidateId") and row.get("candidateId") != fix_binding.get("fixCandidateId"):
            blockers.append(f"retest_wrong_candidate:{cid}")

    closed = len(blockers) == 0
    return {
        "ok": closed,
        "blockers": blockers,
        "defectId": defect.defect_id,
        "closed": closed,
        "note": "independent verification required; gate still sees open hard blockers until closed",
    }
