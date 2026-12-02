"""Required FR/F matrix expansion — unknown stays in denominator (D20-13)."""

from __future__ import annotations

from typing import Any

from agentforge.contracts.quality import ReleaseScope
from agentforge.quality.requirements import ALWAYS_REQUIRED_IDS, requirement_by_id
from agentforge.quality.schedule import audit_coverage_gaps, expand_required_cases

# Fault window labels for F-01～F-20 (plan §8); evidence still required per case.
FAULT_WINDOWS: dict[str, str] = {f"F-{i:02d}": f"fault_window_{i:02d}" for i in range(1, 21)}

# Cross-module combinations that must appear as explicit cells (not silent drops).
CROSS_MODULE_CELLS = (
    "QF-01",
    "QF-02",
    "QF-03",
    "QF-04",
    "QF-05",
    "QF-06",
    "QF-07",
)


def expand_required_matrix(
    scope: ReleaseScope,
    *,
    product_ids: list[str] | None = None,
    environment_ids: list[str] | None = None,
    include_cross_module: bool = True,
) -> dict[str, Any]:
    """Expand scope into case × product × environment cells; never drop not_run."""
    base = expand_required_cases(scope)
    products = list(product_ids or ["env_unspecified_product"])
    envs = list(environment_ids or ["env_unspecified"])
    cells: list[dict[str, Any]] = []
    for case in base:
        rid = case["requirementId"]
        for pid in products:
            for env in envs:
                cells.append(
                    {
                        **case,
                        "cellId": f"{case['testCaseId']}__{pid}__{env}",
                        "productId": pid,
                        "environmentId": env,
                        "status": "not_run",
                        "required": rid not in scope.disabled_optional,
                    }
                )
    if include_cross_module:
        for qf in CROSS_MODULE_CELLS:
            cells.append(
                {
                    "testCaseId": f"case_{qf}",
                    "requirementId": qf,
                    "cellId": f"case_{qf}__cross",
                    "productId": None,
                    "environmentId": "cross_module",
                    "status": "not_run",
                    "required": True,
                    "minEvidenceLevel": "unit_mechanism",
                }
            )
    fault_ids = sorted(rid for rid in scope.requirement_ids if rid.startswith("F-"))
    return {
        "scopeId": scope.scope_id,
        "scopeHash": scope.scope_hash,
        "cells": cells,
        "denominator": len(cells),
        "faultRequirementIds": fault_ids,
        "alwaysRequiredCount": len(ALWAYS_REQUIRED_IDS - set(scope.disabled_optional)),
        "note": "not_run/unknown remain in denominator — cannot drop unexecuted cells",
    }


def run_fault_matrix(
    scope: ReleaseScope,
    *,
    outcomes: dict[str, str] | None = None,
    execute: bool = False,
    all_mock: bool = False,
) -> dict[str, Any]:
    """Evaluate F-01～F-20 outcomes; missing → not_run gap, not silent pass."""
    if not execute:
        return {
            "ok": False,
            "status": "not_run",
            "blockers": ["execute=false"],
            "results": [],
            "note": "fault injection requires authorized execute in isolation",
        }
    if all_mock:
        return {
            "ok": False,
            "status": "needs_verification",
            "blockers": ["all_mock_insufficient_for_real_faults"],
            "results": [],
            "note": "unit mocks alone cannot close OS/queue/product/file fault requirements",
        }
    outcomes = outcomes or {}
    results: list[dict[str, Any]] = []
    blockers: list[str] = []
    for rid in sorted(FAULT_WINDOWS):
        if rid in scope.disabled_optional:
            continue
        if rid not in scope.requirement_ids:
            continue
        outcome = outcomes.get(rid, "not_run")
        row = {
            "requirementId": rid,
            "window": FAULT_WINDOWS[rid],
            "outcome": outcome,
        }
        results.append(row)
        if outcome in {"not_run", "skipped", "unknown", "blocked"}:
            blockers.append(f"fault_gap:{rid}:{outcome}")
        elif outcome == "failed":
            blockers.append(f"fault_failed:{rid}")
    return {
        "ok": len(blockers) == 0,
        "status": "passed" if not blockers else "needs_verification",
        "blockers": blockers,
        "results": results,
        "denominator": len(results),
    }


def audit_matrix_coverage(
    scope: ReleaseScope,
    *,
    executed_cell_ids: set[str] | None = None,
    executed_requirement_ids: set[str] | None = None,
    matrix: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Coverage audit: requirements + cells; dropping not_run is forbidden."""
    req_audit = audit_coverage_gaps(scope, executed_requirement_ids or set())
    matrix = matrix or expand_required_matrix(scope)
    cells = matrix["cells"]
    executed_cell_ids = executed_cell_ids or set()
    missing_cells = sorted(
        c["cellId"] for c in cells if c.get("required") and c["cellId"] not in executed_cell_ids
    )
    # Attempted silent shrink: executed set claims pass while cells missing
    silent_shrink = bool(executed_requirement_ids) and bool(missing_cells)
    catalog = requirement_by_id()
    unknown_ids = sorted(
        rid
        for rid in (executed_requirement_ids or set())
        if rid not in catalog and not rid.startswith("QF-")
    )
    return {
        "ok": req_audit["ok"] and len(missing_cells) == 0 and not unknown_ids,
        "requirements": req_audit,
        "missingCellIds": missing_cells,
        "cellDenominator": matrix["denominator"],
        "cellsExecuted": len(executed_cell_ids),
        "unknownRequirementIds": unknown_ids,
        "silentShrinkSuspected": silent_shrink,
        "note": "cannot mark coverage complete by deleting not_run cells",
    }
