"""External Agent product adapters."""

from agentforge.adapters.base import AdapterCapabilityMatrix, AgentAdapter
from agentforge.adapters.registry import get_adapter, list_adapter_ids

__all__ = [
    "AdapterCapabilityMatrix",
    "AgentAdapter",
    "get_adapter",
    "list_adapter_ids",
]


def __getattr__(name: str) -> object:
    if name == "BuiltinAgentAdapter":
        from agentforge.adapters.builtin_agent import BuiltinAgentAdapter

        return BuiltinAgentAdapter
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
