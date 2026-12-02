"""Optional builtin executor scope verifiers (D20-15 / BE-13)."""

from __future__ import annotations

from typing import Any


def verify_enabled_builtin_profile(
    *,
    scope_disabled: bool,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Builtin N/A only when scope disables it; enabled requires real measurement."""
    evidence = evidence or {}
    blockers: list[str] = []
    if scope_disabled:
        if evidence.get("outcome") not in {None, "n_a"}:
            blockers.append("disabled_builtin_must_be_na")
        if evidence.get("countsTowardFr06") is True:
            blockers.append("builtin_cannot_count_fr06")
        return {
            "ok": len(blockers) == 0,
            "blockers": blockers,
            "status": "optional_n_a",
            "requirementId": "BE-13",
        }

    # Enabled in scope
    if evidence.get("outcome") == "n_a":
        blockers.append("enabled_builtin_cannot_na_without_measurement")
    if evidence.get("realModelCall") is not True:
        blockers.append("builtin_model_unmeasured")
    if evidence.get("toolPathVerified") is not True:
        blockers.append("builtin_tool_path_unverified")
    if evidence.get("stopRecoveryVerified") is not True:
        blockers.append("builtin_stop_recovery_unverified")
    if evidence.get("defaultCapabilitiesDisabled") is not True:
        blockers.append("default_capabilities_not_disabled")
    if evidence.get("selfReportedIdentity") is True:
        blockers.append("self_reported_identity_rejected")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "status": "passed" if not blockers else "needs_verification",
        "requirementId": "BE-13",
    }
