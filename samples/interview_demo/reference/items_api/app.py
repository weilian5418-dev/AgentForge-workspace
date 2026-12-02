"""Reference Role A pagination + Role B wiring — offline fixture only."""

from __future__ import annotations

import uuid
from typing import Any

from items_api.store import Item, ItemStore
from items_api.validation import ValidationError, validate_create_payload

_STORE = ItemStore()


def reset_store_for_tests() -> None:
    global _STORE
    _STORE = ItemStore()


def create_item(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        normalized = validate_create_payload(payload)
    except ValidationError as exc:
        return {"status": "rejected", "errorCode": exc.code, "detail": exc.message}

    item_id = str(normalized.get("id") or f"item_{uuid.uuid4().hex[:8]}")
    name = str(normalized["name"])
    qty = int(normalized["qty"])
    item = _STORE.upsert(Item(item_id=item_id, name=name, qty=qty))
    return {
        "status": "created",
        "item": {"id": item.item_id, "name": item.name, "qty": item.qty},
    }


def list_items(query: dict[str, Any] | None = None) -> dict[str, Any]:
    query = query or {}
    try:
        limit = int(query.get("limit", 50))
        offset = int(query.get("offset", 0))
    except (TypeError, ValueError):
        return {
            "status": "rejected",
            "errorCode": "invalid_paging",
            "detail": "limit and offset must be integers",
        }
    if limit < 0 or offset < 0:
        return {
            "status": "rejected",
            "errorCode": "invalid_paging",
            "detail": "limit and offset must be >= 0",
        }

    all_items = [
        {"id": item.item_id, "name": item.name, "qty": item.qty} for item in _STORE.list_all()
    ]
    total = len(all_items)
    page = all_items[offset : offset + limit]
    next_offset = offset + len(page)
    return {
        "status": "ok",
        "items": page,
        "total": total,
        "limit": limit,
        "offset": offset,
        "nextOffset": next_offset if next_offset < total else None,
    }
