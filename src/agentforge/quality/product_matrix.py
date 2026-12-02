"""External product distinctness helpers (D20-08)."""

from __future__ import annotations

from typing import Any


def external_product_ids(products: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for p in products:
        if p.get("kind") == "builtin":
            continue
        pid = p.get("productId")
        if isinstance(pid, str) and pid:
            out.append(pid)
    return out


def assert_dual_external_products(products: list[dict[str, Any]]) -> dict[str, Any]:
    """FR-06: two distinct external products; builtin never counts."""
    blockers: list[str] = []
    builtins = [p.get("productId") for p in products if p.get("kind") == "builtin"]
    if builtins:
        blockers.append(f"builtin_excluded_from_fr06:{builtins}")
    ids = external_product_ids(products)
    if len(ids) < 2:
        blockers.append("need_two_external_products")
    if len(set(ids)) < 2:
        blockers.append("product_ids_not_distinct")
    adapters = {p.get("adapterId") for p in products if p.get("kind") != "builtin"}
    # Distinct adapter alone is not enough if productId collapsed
    if len(adapters) >= 2 and len(set(ids)) < 2:
        blockers.append("adapter_only_not_dual_product")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "externalProductIds": ids,
        "note": "BE-13 builtin never satisfies FR-06 dual external products",
    }
