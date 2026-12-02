"""Evaluation scope authorization — not a blank check for spend (D18-12)."""

from __future__ import annotations

from agentforge.contracts.evaluation import AuthorizationStatus, EvaluationPlan


class EvaluationAuthError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def authorize_plan_execution(
    plan: EvaluationPlan,
    *,
    authorization_ack: bool,
    budget_ack: bool,
    real_product_ack: bool,
    scripted: bool = False,
) -> EvaluationPlan:
    if plan.execute:
        raise EvaluationAuthError("already_executable", "plan already marked executable")
    if not authorization_ack or not budget_ack:
        raise EvaluationAuthError(
            "not_authorized",
            "explicit authorizationAck and budgetAck required",
        )
    if plan.real_product_evidence_required and not real_product_ack:
        raise EvaluationAuthError(
            "real_product_ack_required",
            "realProductAck required when plan demands real product evidence",
        )
    status: AuthorizationStatus = "scripted_authorization" if scripted else "scope_authorized"
    return plan.model_copy(
        update={
            "authorization_status": status,
            "execute": True,
        }
    )


def assert_trial_authorized(plan: EvaluationPlan) -> None:
    if not plan.execute or plan.authorization_status == "not_authorized":
        raise EvaluationAuthError(
            "not_authorized",
            "plan is not authorized for trial start",
        )
    if plan.authorization_status == "revoked":
        raise EvaluationAuthError("revoked", "evaluation authorization revoked")
