"""Shared adapter result helpers — capability vs operation status stay distinct."""

from __future__ import annotations

from typing import Any, Literal

CapabilityStatus = Literal["supported", "unsupported", "unknown", "failed"]
OperationStatus = Literal["succeeded", "sent", "failed", "unknown", "unsupported"]


def capability_outcome(
    status: CapabilityStatus,
    *,
    detail: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"status": status}
    if detail:
        payload["detail"] = detail
    payload.update(extra)
    return payload


def operation_outcome(
    status: OperationStatus,
    *,
    detail: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"status": status}
    if detail:
        payload["detail"] = detail
    payload.update(extra)
    return payload


# Capability-oriented alias used by inspect / capability probes.
outcome = capability_outcome


def unsupported(detail: str) -> dict[str, Any]:
    return capability_outcome("unsupported", detail=detail)


def unknown(detail: str) -> dict[str, Any]:
    return capability_outcome("unknown", detail=detail)


def failed(detail: str) -> dict[str, Any]:
    return capability_outcome("failed", detail=detail)


def succeeded(detail: str, **extra: Any) -> dict[str, Any]:
    return operation_outcome("succeeded", detail=detail, **extra)


def sent(detail: str, **extra: Any) -> dict[str, Any]:
    return operation_outcome("sent", detail=detail, **extra)
