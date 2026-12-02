"""T0 dual-product main-chain scenario (D20-08～12)."""

from __future__ import annotations

from typing import Any

from agentforge.quality.environments import verify_product_requirements
from agentforge.quality.formal_client import FormalClient
from agentforge.quality.native_verifiers import (
    run_native_approval_roundtrip,
    verify_quiescent_candidate,
    verify_recovery_without_replay,
)
from agentforge.quality.product_matrix import assert_dual_external_products
from agentforge.quality.verifiers import (
    run_independent_review,
    verify_bound_acceptance,
    verify_check_execution,
    verify_integration_provenance,
    verify_message_receipts,
    verify_rework_chain,
)


class T0Error(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def verify_developer_workspaces(workspaces: list[dict[str, Any]]) -> dict[str, Any]:
    blockers: list[str] = []
    if len(workspaces) < 2:
        blockers.append("need_two_developer_workspaces")
    ids = [w.get("workspaceId") for w in workspaces]
    if len(set(ids)) < 2:
        blockers.append("workspaces_not_distinct")
    sessions = [w.get("sessionRef") for w in workspaces]
    if len(set(sessions)) < 2:
        blockers.append("sessions_not_distinct")
    for w in workspaces:
        if w.get("confirmed") is not True and w.get("writesObserved") is True:
            blockers.append(f"unconfirmed_writes:{w.get('workspaceId')}")
        if not w.get("cwdVerified"):
            blockers.append(f"cwd_unverified:{w.get('workspaceId')}")
        if w.get("sharedFullHistory") is True:
            blockers.append(f"shared_full_history:{w.get('workspaceId')}")
    return {"ok": len(blockers) == 0, "blockers": blockers}


def run_dual_product_task(
    *,
    products: list[dict[str, Any]],
    workspaces: list[dict[str, Any]] | None = None,
    client: FormalClient | None = None,
    execute: bool = False,
    authorize: bool = False,
) -> dict[str, Any]:
    """Prepare / optionally start dual-product T0; default execute=false."""
    dual = assert_dual_external_products(products)
    env = verify_product_requirements(products=products)
    ws = verify_developer_workspaces(workspaces or [])
    client = client or FormalClient()

    blockers = list(dual["blockers"]) + list(env["blockers"])
    if workspaces is not None:
        blockers.extend(ws["blockers"])

    if not execute:
        return {
            "status": "not_run",
            "ok": False,
            "blockers": blockers or ["execute=false"],
            "dual": dual,
            "products": env,
            "workspaces": ws,
            "runId": None,
            "note": "no product calls without execute+authorize",
        }

    if not authorize:
        return {
            "status": "blocked",
            "ok": False,
            "blockers": blockers + ["execute_not_authorized"],
            "dual": dual,
            "products": env,
            "workspaces": ws,
            "runId": None,
        }

    if blockers:
        return {
            "status": "blocked",
            "ok": False,
            "blockers": blockers,
            "dual": dual,
            "products": env,
            "workspaces": ws,
            "runId": None,
        }

    if not client.has_create_run_hook:
        return {
            "status": "blocked",
            "ok": False,
            "blockers": ["create_run_hook_absent"],
            "dual": dual,
            "products": env,
            "workspaces": ws,
            "runId": None,
            "note": "refusing to forge pending demo Run",
        }

    run_id = client.create_run(
        case_run_id="t0_dual",
        test_case_id="case_t0_dual_product",
        requirement_id="FR-06",
        plan_id="t0",
    )
    return {
        "status": "started",
        "ok": True,
        "blockers": [],
        "dual": dual,
        "products": env,
        "workspaces": ws,
        "runId": run_id,
    }


def verify_t0_chain(evidence: dict[str, Any]) -> dict[str, Any]:
    """Aggregate T0 predicates from ledger-shaped evidence; never invent passes."""
    parts: dict[str, Any] = {}
    gaps: list[str] = []

    products = evidence.get("products") or []
    parts["dual"] = assert_dual_external_products(products)
    if not parts["dual"]["ok"]:
        gaps.extend(parts["dual"]["blockers"])

    parts["workspaces"] = verify_developer_workspaces(evidence.get("workspaces") or [])
    if not parts["workspaces"]["ok"]:
        gaps.extend(parts["workspaces"]["blockers"])

    parts["receipts"] = verify_message_receipts(evidence.get("receipts") or [])
    if not parts["receipts"]["ok"]:
        gaps.extend(parts["receipts"]["blockers"])

    review = evidence.get("review")
    if review is None:
        gaps.append("missing_independent_review")
        parts["review"] = {"ok": False, "blockers": ["missing_independent_review"]}
    else:
        parts["review"] = run_independent_review(review)
        if not parts["review"]["ok"]:
            gaps.extend(parts["review"]["blockers"])

    rework = evidence.get("rework")
    if rework is None:
        gaps.append("missing_rework_chain")
        parts["rework"] = {"ok": False, "blockers": ["missing_rework_chain"]}
    else:
        parts["rework"] = verify_rework_chain(rework)
        if not parts["rework"]["ok"]:
            gaps.extend(parts["rework"]["blockers"])

    native = evidence.get("native") or {}
    parts["native"] = run_native_approval_roundtrip(
        approve_record=native.get("approve"),
        reject_record=native.get("reject"),
        execute=bool(evidence.get("execute", False)),
    )
    if not parts["native"]["ok"]:
        gaps.extend(parts["native"]["blockers"])

    stop = evidence.get("stop")
    if stop is None:
        gaps.append("missing_stop_observation")
        parts["stop"] = {"ok": False, "blockers": ["missing_stop_observation"]}
    else:
        parts["stop"] = verify_quiescent_candidate(stop)
        if not parts["stop"]["ok"]:
            gaps.extend(parts["stop"]["blockers"])

    recovery = evidence.get("recovery")
    if recovery is None:
        gaps.append("missing_recovery")
        parts["recovery"] = {"ok": False, "blockers": ["missing_recovery"]}
    else:
        parts["recovery"] = verify_recovery_without_replay(recovery)
        if not parts["recovery"]["ok"]:
            gaps.extend(parts["recovery"]["blockers"])

    integration = evidence.get("integration")
    if integration is None:
        gaps.append("missing_integration")
        parts["integration"] = {"ok": False, "blockers": ["missing_integration"]}
    else:
        parts["integration"] = verify_integration_provenance(integration)
        if not parts["integration"]["ok"]:
            gaps.extend(parts["integration"]["blockers"])

    checks = evidence.get("checks")
    if checks is None:
        gaps.append("missing_checks")
        parts["checks"] = {"ok": False, "blockers": ["missing_checks"]}
    else:
        parts["checks"] = verify_check_execution(checks)
        if not parts["checks"]["ok"]:
            gaps.extend(parts["checks"]["blockers"])

    acceptance = evidence.get("acceptance")
    if acceptance is None:
        gaps.append("missing_acceptance")
        parts["acceptance"] = {"ok": False, "blockers": ["missing_acceptance"]}
    else:
        parts["acceptance"] = verify_bound_acceptance(acceptance)
        if not parts["acceptance"]["ok"]:
            gaps.extend(parts["acceptance"]["blockers"])

    # Partial completed run without native/review/recovery stays partial — not full T0
    decision = "passed" if not gaps else "needs_verification"
    if any(
        g.startswith("reject_but_executed")
        or "old_worker" in g
        or "hand_filled" in g
        or "self_review" in g
        for g in gaps
    ):
        decision = "needs_fix"

    return {
        "ok": len(gaps) == 0,
        "decision": decision,
        "gaps": gaps,
        "parts": parts,
        "releaseEligible": False,  # T0 verify never auto-publishes
        "note": "missing native/review/recovery → partial, not full T0 pass",
    }
