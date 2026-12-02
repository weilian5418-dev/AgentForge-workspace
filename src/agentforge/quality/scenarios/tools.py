"""MCP target-call verifiers (D20-15 / FR-18)."""

from __future__ import annotations

from typing import Any


def verify_mcp_target_call(evidence: dict[str, Any]) -> dict[str, Any]:
    blockers: list[str] = []
    level = evidence.get("evidenceLevel")
    if evidence.get("countsAsSecondProduct") is True:
        blockers.append("mcp_is_not_second_product")
    if level == "protocol_fixture" and evidence.get("claimedRealTargetService") is True:
        blockers.append("fixture_claimed_as_real_target")
    if level == "real_target_service":
        if evidence.get("authorizedTarget") is not True:
            blockers.append("target_not_authorized")
        if evidence.get("actualCallObserved") is not True:
            blockers.append("no_actual_mcp_call")
    if evidence.get("sideEffectUnknown") is True and evidence.get("blindRetry") is True:
        blockers.append("unknown_side_effect_blind_retry")
    if (
        evidence.get("stdioClaimedSupported") is True
        and evidence.get("stdioImplemented") is not True
    ):
        blockers.append("stdio_unsupported_claimed")
    if (
        evidence.get("oauthClaimedSupported") is True
        and evidence.get("oauthImplemented") is not True
    ):
        blockers.append("oauth_unsupported_claimed")
    if evidence.get("cancelHonored") is False and evidence.get("cancelRequested") is True:
        blockers.append("cancel_not_honored")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "requirementId": "FR-18",
        "note": "MCP is not a full product adapter and does not satisfy FR-06",
    }
