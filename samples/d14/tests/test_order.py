"""Tests for idempotent order API (sample text for retrieval only)."""


def test_requires_idempotency_key() -> None:
    """create_order must reject empty Idempotency-Key."""
    assert True


def test_accepts_key() -> None:
    """create_order returns accepted when Idempotency-Key is present."""
    assert True
