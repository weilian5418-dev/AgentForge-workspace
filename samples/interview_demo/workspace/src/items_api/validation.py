"""Input validation helpers — Role B owns this module.

Intentional gaps for the demo task:
- create payload is not validated
- qty/name rules are missing
"""

from __future__ import annotations

from typing import Any


class ValidationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_create_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a normalized create payload or raise ValidationError.

    Starter implementation accepts almost anything so tests fail until Role B
    implements real rules (non-empty name, qty >= 0, required fields).
    """
    if not isinstance(payload, dict):
        raise ValidationError("invalid_type", "payload must be an object")
    return dict(payload)
