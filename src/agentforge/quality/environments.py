"""Isolated campaign environment prerequisites (D20-06)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentforge.operations.support import detect_privilege_assumptions, path_supports_non_ascii


class EnvironmentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def verify_product_requirements(
    *,
    products: list[dict[str, Any]],
    require_native_capability: bool = True,
    require_login: bool = True,
) -> dict[str, Any]:
    blockers: list[str] = []
    if len(products) < 2:
        blockers.append("need_two_distinct_external_products")
    ids = [p.get("productId") for p in products]
    if len(set(ids)) < 2:
        blockers.append("product_ids_not_distinct")
    for p in products:
        if p.get("kind") == "builtin":
            blockers.append(f"builtin_not_external:{p.get('productId')}")
        if require_login and p.get("authStatus") not in {"authenticated", "valid"}:
            blockers.append(f"not_logged_in:{p.get('productId')}")
        if require_native_capability:
            caps = p.get("capabilities") or {}
            if caps.get("nativeApproval") in {None, "unsupported", "unknown"}:
                blockers.append(f"native_unsupported:{p.get('productId')}")
            if caps.get("createSession") in {None, "unsupported", "unknown"}:
                blockers.append(f"session_unsupported:{p.get('productId')}")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "status": "ready" if not blockers else "blocked",
    }


def prepare_campaign_environment(
    *,
    work_root: Path,
    products: list[dict[str, Any]] | None = None,
    runner_available: bool = False,
    attach_private_session: bool = False,
    mutate_business_db: bool = False,
) -> dict[str, Any]:
    if attach_private_session:
        raise EnvironmentError(
            "refuse_private_attach",
            "will not attach private product sessions",
        )
    if mutate_business_db:
        raise EnvironmentError(
            "refuse_business_db",
            "campaign must not mutate day-to-day business databases",
        )
    root = work_root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    product_check = verify_product_requirements(products=products or [])
    return {
        "workRoot": str(root),
        "privilege": detect_privilege_assumptions(),
        "nonAsciiPath": path_supports_non_ascii(root / "测试 路径"),
        "runnerAvailable": runner_available,
        "products": product_check,
        "executable": product_check["ok"] and runner_available,
        "status": "blocked" if not product_check["ok"] else "prepared",
        "note": "missing external product native capability stays blocked — do not patch supported",
    }
