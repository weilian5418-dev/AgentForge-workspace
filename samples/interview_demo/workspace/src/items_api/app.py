"""Minimal items HTTP-ish API (stdlib callables, no framework required).

Role split for interview demo:
- Role A (product 1): pagination on list_items
- Role B (product 2): validation on create_item
"""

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
    name = str(normalized.get("name") or "")
    qty = int(normalized.get("qty") or 0)
    item = _STORE.upsert(Item(item_id=item_id, name=name, qty=qty))
    return {
        "status": "created",
        "item": {"id": item.item_id, "name": item.name, "qty": item.qty},
    }


def list_items(query: dict[str, Any] | None = None) -> dict[str, Any]:
    """List items.

    Demo gap: ignores limit/offset/cursor; returns the full collection.
    Role A should add pagination and keep validation rejections unchanged.
    """
    _ = query
    items = [
        {"id": item.item_id, "name": item.name, "qty": item.qty} for item in _STORE.list_all()
    ]
    return {"status": "ok", "items": items, "total": len(items)}
