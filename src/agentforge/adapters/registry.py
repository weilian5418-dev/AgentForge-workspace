"""Known agent product adapters (D03 + D17 builtin)."""

from __future__ import annotations

from typing import Any

from agentforge.adapters.claude_code_agent import ClaudeCodeAgentAdapter
from agentforge.adapters.cli_agent import CliCodingAgentAdapter
from agentforge.adapters.cursor_agent import CursorAgentAdapter
from agentforge.adapters.deepseek_harness_agent import DeepseekHarnessAgentAdapter
from agentforge.adapters.workbuddy_agent import WorkbuddyAgentAdapter

# Builtin adapter is registered by id without importing at module import time
# to avoid adapters ↔ builtin circular imports.
_BUILTIN_ADAPTER_ID = "builtin_agent"

_ADAPTERS: dict[str, Any] = {
    CursorAgentAdapter.adapter_id: CursorAgentAdapter,
    CliCodingAgentAdapter.adapter_id: CliCodingAgentAdapter,
    ClaudeCodeAgentAdapter.adapter_id: ClaudeCodeAgentAdapter,
    WorkbuddyAgentAdapter.adapter_id: WorkbuddyAgentAdapter,
    DeepseekHarnessAgentAdapter.adapter_id: DeepseekHarnessAgentAdapter,
    _BUILTIN_ADAPTER_ID: None,  # lazy
}


def list_adapter_ids() -> list[str]:
    return sorted(_ADAPTERS)


def get_adapter(adapter_id: str) -> Any:
    if adapter_id == _BUILTIN_ADAPTER_ID:
        from agentforge.adapters.builtin_agent import BuiltinAgentAdapter

        return BuiltinAgentAdapter()
    cls = _ADAPTERS.get(adapter_id)
    if cls is None:
        raise KeyError(f"Unknown adapterId: {adapter_id}")
    return cls()
