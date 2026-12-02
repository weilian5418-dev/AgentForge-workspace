"""Native approval and interrupt/recovery verifiers (D20-10 / D20-11)."""

from __future__ import annotations

from typing import Any


class NativeVerifierError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def verify_native_scope_and_ack(record: dict[str, Any]) -> dict[str, Any]:
    """request → platform decision → forward/ack → effect; scope must not expand."""
    blockers: list[str] = []
    if record.get("capability") in {None, "unsupported", "unknown"}:
        blockers.append("native_unsupported")
    if not record.get("nativeRequestId"):
        blockers.append("missing_native_request")
    if record.get("userDecision") not in {"approve", "reject"}:
        blockers.append("missing_user_decision")
    if record.get("ackSource") not in {"adapter_host"}:
        blockers.append("ack_not_from_adapter_host")
    if record.get("dontAskBypass") is True:
        blockers.append("dont_ask_bypass")
    if record.get("platformMcpPermitAsNative") is True:
        blockers.append("mcp_permit_as_native")
    if record.get("manualClickAsAuto") is True:
        blockers.append("manual_click_as_auto")
    if record.get("lateAckHonored") is True:
        blockers.append("late_ack_honored")
    if record.get("paramDriftHonored") is True:
        blockers.append("param_drift_honored")
    if record.get("scopeExpanded") is True:
        blockers.append("scope_expanded")
    if record.get("sessionMismatch") is True:
        blockers.append("session_mismatch")
    if record.get("instanceMismatch") is True:
        blockers.append("instance_mismatch")
    # Effect must match decision
    decision = record.get("userDecision")
    effect = record.get("executionEffect")
    if decision == "approve" and effect not in {"executed", "allowed"}:
        blockers.append(f"approve_without_effect:{effect}")
    if decision == "reject" and effect in {"executed", "allowed"}:
        blockers.append("reject_but_executed")
    if decision == "reject" and record.get("nativeConfirmed") is True:
        blockers.append("reject_marked_native_confirmed")
    return {"ok": len(blockers) == 0, "blockers": blockers, "decision": decision}


def run_native_approval_roundtrip(
    *,
    approve_record: dict[str, Any] | None,
    reject_record: dict[str, Any] | None,
    execute: bool = False,
) -> dict[str, Any]:
    """Require at least one real approve and one reject chain when execute=true."""
    if not execute:
        return {
            "ok": False,
            "status": "not_run",
            "blockers": ["execute=false"],
            "note": "native roundtrip requires authorized execute",
        }
    blockers: list[str] = []
    results: dict[str, Any] = {}
    if approve_record is None:
        blockers.append("missing_approve_chain")
    else:
        results["approve"] = verify_native_scope_and_ack(approve_record)
        if not results["approve"]["ok"]:
            blockers.extend(f"approve:{b}" for b in results["approve"]["blockers"])
    if reject_record is None:
        blockers.append("missing_reject_chain")
    else:
        results["reject"] = verify_native_scope_and_ack(reject_record)
        if not results["reject"]["ok"]:
            blockers.extend(f"reject:{b}" for b in results["reject"]["blockers"])
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "chains": results,
        "status": "passed" if not blockers else "needs_verification",
    }


def inject_authorized_interruption(
    *,
    authorize: bool = False,
    target: str = "worker",
) -> dict[str, Any]:
    if not authorize:
        return {
            "ok": False,
            "status": "blocked",
            "reason": "interruption_not_authorized",
            "note": "fault injection requires explicit authorization",
        }
    return {
        "ok": True,
        "status": "injected",
        "target": target,
        "note": "caller must observe real process/file/operation state",
    }


def verify_quiescent_candidate(observation: dict[str, Any]) -> dict[str, Any]:
    """Stop unknown cannot freeze; running children / writes block quiescence."""
    blockers: list[str] = []
    if observation.get("stopStatus") == "unknown":
        blockers.append("stop_unknown_cannot_freeze")
    if observation.get("childProcessRunning") is True:
        blockers.append("child_still_running")
    if observation.get("writesContinuing") is True:
        blockers.append("writes_continuing")
    if observation.get("contentHash") is None and observation.get("freezeRequested") is True:
        blockers.append("freeze_without_content_hash")
    return {"ok": len(blockers) == 0, "blockers": blockers}


def verify_recovery_without_replay(recovery: dict[str, Any]) -> dict[str, Any]:
    """Old worker/attempt/approval/candidate must not pollute new fence."""
    blockers: list[str] = []
    if recovery.get("oldWorkerWroteBack") is True:
        blockers.append("old_worker_wrote_back")
    if recovery.get("oldApprovalReused") is True:
        blockers.append("old_approval_reused")
    if recovery.get("oldCandidateConsumed") is True:
        blockers.append("old_candidate_consumed")
    if recovery.get("blindToolReplay") is True:
        blockers.append("blind_tool_replay")
    if recovery.get("cancelConfusedWithStopComplete") is True:
        blockers.append("cancel_confused_with_stop_complete")
    if recovery.get("newFenceId") and recovery.get("oldFenceId"):
        if recovery["newFenceId"] == recovery["oldFenceId"]:
            blockers.append("fence_not_advanced")
    if recovery.get("sessionOk") is not True:
        blockers.append("session_unverified")
    if recovery.get("workspaceOk") is not True:
        blockers.append("workspace_unverified")
    # File recovery alone is not session recovery
    if recovery.get("filesOk") is True and recovery.get("sessionOk") is not True:
        blockers.append("files_ok_not_session_recovery")
    return {"ok": len(blockers) == 0, "blockers": blockers}
