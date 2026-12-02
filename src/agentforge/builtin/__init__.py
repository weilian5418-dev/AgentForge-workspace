"""Optional platform builtin executor (D17 / BE-13).

Default feature-off. Does not replace external product adapters or MCP tooling.
"""

from __future__ import annotations

__all__ = [
    "BUILTIN_ADAPTER_ID",
    "BUILTIN_PRODUCT_ID",
    "BuiltinExecutorProfile",
    "build_builtin_capability_matrix",
    "is_builtin_enabled",
    "is_platform_builtin_product",
    "validate_builtin_profile",
]


def __getattr__(name: str) -> object:
    if name in __all__:
        from agentforge.builtin import profiles as _profiles

        return getattr(_profiles, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
