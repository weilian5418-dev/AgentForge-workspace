"""Component ownership classification (D19-05)."""

from __future__ import annotations

from typing import Any, Literal

OwnershipClass = Literal["managed", "external"]


def classify_component(component_id: str) -> OwnershipClass:
    external = {"postgres", "external-model", "native-product", "user-database"}
    if component_id in external or component_id.startswith("external-"):
        return "external"
    return "managed"


def ownership_policy() -> dict[str, Any]:
    return {
        "neverStop": ["postgres", "user-database", "native-product"],
        "stopByExactIdentityOnly": True,
        "refuseKillByImageName": True,
        "refuseKillAllPython": True,
        "note": "PID/port alone does not prove ownership",
    }
