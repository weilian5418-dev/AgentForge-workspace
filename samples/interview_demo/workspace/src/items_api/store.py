"""In-memory item store — Role A owns list/query surface.

Intentional gaps for the demo task:
- no pagination
- no stable ordering contract documented for clients
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Item:
    item_id: str
    name: str
    qty: int


@dataclass
class ItemStore:
    _items: dict[str, Item] = field(default_factory=dict)

    def upsert(self, item: Item) -> Item:
        self._items[item.item_id] = item
        return item

    def get(self, item_id: str) -> Item | None:
        return self._items.get(item_id)

    def list_all(self) -> list[Item]:
        # Demo gap: unbounded list; pagination belongs in the API layer.
        return list(self._items.values())
