"""Campaign authorization — fees/faults/execute require explicit grant (D20-06)."""

from __future__ import annotations

from typing import Any

from agentforge.contracts.quality import CampaignPlan


class AuthorizationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def authorize_campaign_plan(
    plan: CampaignPlan,
    *,
    authorize: bool = False,
    allow_fees: bool = False,
    allow_fault_injection: bool = False,
    allow_private_session: bool = False,
    execute: bool = False,
) -> CampaignPlan:
    if allow_private_session:
        raise AuthorizationError(
            "refuse_private_session",
            "campaign must not attach to private native sessions",
        )
    if execute and not authorize:
        raise AuthorizationError(
            "execute_not_authorized",
            "execute=true requires authorize=true",
        )
    if allow_fees and not authorize:
        raise AuthorizationError("fees_not_authorized", "fee spend requires authorization")
    if allow_fault_injection and not authorize:
        raise AuthorizationError(
            "fault_injection_not_authorized",
            "fault injection requires authorization",
        )
    status = "authorized" if authorize else "not_authorized"
    return plan.model_copy(
        update={
            "execute": bool(execute and authorize),
            "authorization_status": status,
        }
    )


def authorization_summary(plan: CampaignPlan) -> dict[str, Any]:
    return {
        "planId": plan.plan_id,
        "execute": plan.execute,
        "authorizationStatus": plan.authorization_status,
        "note": "default execute=false — no product/model calls",
    }
