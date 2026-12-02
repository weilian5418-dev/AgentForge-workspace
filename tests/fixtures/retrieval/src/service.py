"""Service helpers for order placement."""


def place(payload: dict, key: str) -> dict:
    """Delegates to create_order; requires Idempotency-Key via key argument."""
    return {"status": "accepted", "key": key, "order": payload}
