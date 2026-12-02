"""Tool budget bridge — verified_free only in Group B; unknown price hard-fails."""

from __future__ import annotations

from dataclasses import dataclass

from agentforge.models.budget import BudgetError


@dataclass(frozen=True)
class ToolQuote:
    verified_free: bool
    amount: str
    currency: str | None
    price_version: str


def quote_tool_usage(
    *,
    verified_free: bool,
    max_cost: str | None,
    currency: str | None,
) -> ToolQuote:
    if verified_free:
        if max_cost not in (None, "0", "0.0", "0.00"):
            raise BudgetError(
                "price_policy_conflict",
                "verified_free tools cannot declare a positive max_cost",
            )
        return ToolQuote(
            verified_free=True,
            amount="0",
            currency=currency,
            price_version="verified_free_v1",
        )
    if max_cost is None:
        raise BudgetError(
            "HARD_COST_UNAVAILABLE",
            "Unknown tool price cannot pass hard cost gate",
        )
    return ToolQuote(
        verified_free=False,
        amount=max_cost,
        currency=currency,
        price_version="declared_max_v1",
    )


def reserve_for_subject(
    budget_service: object | None,
    *,
    account_id: str | None,
    subject_id: str,
    quote: ToolQuote,
) -> str | None:
    """Reserve against shared account when priced; verified_free skips ledger reserve.

    Group B does not rewrite BudgetReservationRow schema; priced tools require an
    injected budget_service with reserve(call_id=subject_id, ...). Without a service
    and non-free quote → hard fail.
    """
    if quote.verified_free:
        return None
    if budget_service is None or account_id is None:
        raise BudgetError(
            "BUDGET_UNAVAILABLE",
            "Priced tool call requires budget account and service",
        )
    reservation = budget_service.reserve(  # type: ignore[attr-defined]
        account_id=account_id,
        call_id=subject_id,
        amount=quote.amount,
        tokens=0,
    )
    return str(reservation.id)


def settle_tool_usage(
    budget_service: object | None,
    *,
    reservation_id: str | None,
    actual_amount: str = "0",
) -> None:
    if reservation_id is None:
        return
    if budget_service is None:
        raise BudgetError("BUDGET_UNAVAILABLE", "Cannot settle without budget service")
    budget_service.settle(  # type: ignore[attr-defined]
        reservation_id=reservation_id,
        actual_amount=actual_amount,
        actual_tokens=0,
    )


def mark_tool_usage_unresolved(
    budget_service: object | None,
    *,
    reservation_id: str | None,
) -> None:
    if reservation_id is None or budget_service is None:
        return
    mark = getattr(budget_service, "mark_unresolved", None)
    if callable(mark):
        mark(reservation_id=reservation_id)
