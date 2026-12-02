"""Order API surface — requires Idempotency-Key."""


def create_order(payload: dict, *, idempotency_key: str) -> dict:
    if not idempotency_key:
        raise ValueError("Idempotency-Key required")
    return {"status": "accepted", "key": idempotency_key, "order": payload}
