"""Reference Role B validation — offline fixture only."""

from __future__ import annotations

from typing import Any


class ValidationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_create_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError("invalid_type", "payload must be an object")
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("empty_name", "name must be a non-empty string")
    qty = payload.get("qty", 0)
    if not isinstance(qty, int) or isinstance(qty, bool):
        raise ValidationError("invalid_qty", "qty must be an integer")
    if qty < 0:
        raise ValidationError("negative_qty", "qty must be >= 0")
    out = dict(payload)
    out["name"] = name.strip()
    out["qty"] = qty
    return out
