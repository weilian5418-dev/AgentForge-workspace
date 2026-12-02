"""Restored session / workspace / budget reconciliation (D19-14)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Literal

from sqlalchemy.orm import Session

from agentforge.contracts.restore import RestoreObservation


class ReconciliationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


Action = Literal[
    "observe_only",
    "require_reauth",
    "require_new_grant",
    "blocked",
    "reference_completed_result",
]


def inspect_restored_execution(
    session: Session | None,
    *,
    instance_id: str | None = None,
    attach_private_session: bool = False,
) -> dict[str, Any]:
    """Only inspect platform-owned sessions — never attach private product sessions."""
    if attach_private_session:
        raise ReconciliationError(
            "refuse_private_attach",
            "will not attach to private native sessions during restore inspect",
        )
    if session is None:
        return {
            "status": "unknown",
            "supported": False,
            "detail": "no session — inspect unsupported without DB",
            "action": "blocked",
        }
    if not instance_id:
        return {
            "status": "unknown",
            "supported": False,
            "detail": "instance_id required",
            "action": "blocked",
        }
    from sqlalchemy import select

    from agentforge.storage.models import AgentInstanceRow, NativeSessionRow

    inst = session.get(AgentInstanceRow, instance_id)
    if inst is None:
        return {
            "status": "unknown",
            "supported": False,
            "detail": "instance not found",
            "action": "blocked",
        }
    native = None
    if inst.session_ref:
        try:
            native = session.scalars(
                select(NativeSessionRow).where(NativeSessionRow.id == inst.session_ref)
            ).first()
        except Exception:
            native = None
    return {
        "status": "ok" if native is not None else "unknown",
        "supported": True,
        "instanceId": instance_id,
        "lifecycle": getattr(inst, "lifecycle", None),
        "nativeFound": native is not None,
        "action": "observe_only",
        "note": "completed results may be referenced; do not re-execute",
    }


def validate_session_workspace_files(
    *,
    workspace_root: Path | None,
    expected_owner_proof: str | None = None,
    actual_owner_proof: str | None = None,
) -> RestoreObservation:
    obs_id = "robs_" + uuid.uuid4().hex
    if workspace_root is None:
        return RestoreObservation(
            observation_id=obs_id,
            plan_id="plan_unknown",
            kind="workspace_files",
            status="unknown",
            detail="workspace_root missing",
        )
    root = workspace_root.expanduser().resolve()
    if not root.exists():
        return RestoreObservation(
            observation_id=obs_id,
            plan_id="plan_unknown",
            kind="workspace_files",
            status="blocked",
            detail="workspace path missing after restore",
        )
    if expected_owner_proof and actual_owner_proof and expected_owner_proof != actual_owner_proof:
        return RestoreObservation(
            observation_id=obs_id,
            plan_id="plan_unknown",
            kind="workspace_files",
            status="blocked",
            detail="directory identity/owner proof changed — require re-authorization",
        )
    return RestoreObservation(
        observation_id=obs_id,
        plan_id="plan_unknown",
        kind="workspace_files",
        status="ok",
        detail="workspace path present; file-level native verify still separate",
    )


def reconcile_restored_budget(
    *,
    reserved: float | None,
    consumed: float | None,
    reset_consumed: bool = False,
    forge_unsent: bool = False,
) -> dict[str, Any]:
    """Pending fees / consumed once must not be cleared by restore."""
    if reset_consumed:
        raise ReconciliationError(
            "refuse_reset_consumed",
            "restore must not zero consumed budget or once-authorizations",
        )
    if forge_unsent:
        raise ReconciliationError(
            "refuse_forge_unsent",
            "manual assertion cannot forge unsent to avoid re-billing",
        )
    return {
        "ok": True,
        "reserved": reserved,
        "consumed": consumed,
        "cleared": False,
        "action": "observe_only",
        "note": "re-authorize model grants if expired; do not replay charged calls",
    }


def propose_recovery_action(
    *,
    inspect_status: str,
    login_valid: bool | None,
    grant_valid: bool | None,
    workspace_ok: bool,
    completed_result_available: bool = False,
) -> dict[str, Any]:
    if completed_result_available and inspect_status in {"ok", "unknown"}:
        return {
            "action": "reference_completed_result",
            "reexecute": False,
            "detail": "prefer referencing completed result over re-run",
        }
    if login_valid is False:
        return {"action": "require_reauth", "reexecute": False}
    if grant_valid is False:
        return {"action": "require_new_grant", "reexecute": False}
    if not workspace_ok or inspect_status == "blocked":
        return {"action": "blocked", "reexecute": False}
    if inspect_status == "unknown":
        return {"action": "blocked", "reexecute": False, "detail": "unsupported inspect"}
    return {"action": "observe_only", "reexecute": False}
