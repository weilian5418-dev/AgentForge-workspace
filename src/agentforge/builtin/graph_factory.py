"""Explicit create_agent construction for builtin executor (D17-09)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain.agents import create_agent

from agentforge.builtin.limits import ExecutionLimits, LimitCounters
from agentforge.builtin.middleware import BuiltinBoundMiddleware
from agentforge.builtin.model_bridge import GatewayChatModel
from agentforge.builtin.state import BuiltinAgentState
from agentforge.builtin.tools import (
    REGISTERED_TOOL_NAMES,
    TOOLSET_VERSION,
    build_registered_toolset,
    toolset_snapshot_hash,
)


class BuiltinGraphError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def assert_graph_toolset(tools: list[Any], *, expected_names: set[str] | None = None) -> None:
    expected = expected_names or set(REGISTERED_TOOL_NAMES)
    actual: set[str] = set()
    for tool in tools:
        name = getattr(tool, "name", None)
        if not isinstance(name, str) or not name:
            raise BuiltinGraphError("INVALID_TOOLSET", "tool missing name")
        actual.add(name)
    extra = actual - expected
    missing = expected - actual
    # Reject default framework tools that must never appear.
    forbidden = {"task", "execute", "bash", "edit", "write_file", "read_file"} & (
        actual - set(REGISTERED_TOOL_NAMES)
    )
    # read_file is registered — remove from forbidden if present in expected.
    forbidden -= set(REGISTERED_TOOL_NAMES)
    if forbidden:
        raise BuiltinGraphError(
            "FORBIDDEN_DEFAULT_TOOLS",
            f"unexpected default tools exposed: {sorted(forbidden)}",
        )
    if extra:
        raise BuiltinGraphError("EXTRA_TOOLS", f"tools not in snapshot: {sorted(extra)}")
    if missing:
        raise BuiltinGraphError("MISSING_TOOLS", f"required tools missing: {sorted(missing)}")


def build_registered_toolset_for_broker(
    broker_invoke: Callable[[str, dict[str, Any]], str],
) -> list[Any]:
    tools = build_registered_toolset(broker_call=broker_invoke)
    assert_graph_toolset(tools)
    return tools


def build_executor_graph(
    *,
    model: GatewayChatModel,
    broker_invoke: Callable[[str, dict[str, Any]], str],
    checkpointer: Any | None = None,
    limits: ExecutionLimits | None = None,
    counters: LimitCounters | None = None,
    system_prompt: str | None = None,
) -> Any:
    if not isinstance(model, GatewayChatModel):
        raise BuiltinGraphError(
            "INVALID_MODEL",
            "create_agent requires GatewayChatModel instance; model strings are forbidden",
        )
    tools = build_registered_toolset_for_broker(broker_invoke)
    assert_graph_toolset(tools)
    # Ensure model bind_tools view matches snapshot names.
    authorized = set(REGISTERED_TOOL_NAMES)
    model = model.bind_tools(tools)
    model.authorized_tool_names = authorized

    middleware = [
        BuiltinBoundMiddleware(
            broker_invoke=broker_invoke,
            limits=limits or ExecutionLimits(),
            counters=counters or LimitCounters(),
            authorized_tool_names=authorized,
        )
    ]
    graph = create_agent(
        model=model,
        tools=tools,
        system_prompt=system_prompt
        or (
            "You are a platform-bound builtin executor. "
            "Only use registered tools. Never claim approvals, releases, or test passes. "
            "finish_work only proposes submission."
        ),
        middleware=middleware,
        state_schema=BuiltinAgentState,  # type: ignore[arg-type]
        checkpointer=checkpointer,
        response_format=None,
        cache=None,
    )
    return graph


def resolve_runtime_context(
    *,
    session_id: str,
    session_ref: str,
    toolset_version: str = TOOLSET_VERSION,
) -> dict[str, Any]:
    if toolset_version != TOOLSET_VERSION:
        raise BuiltinGraphError(
            "TOOLSET_VERSION_MISMATCH",
            f"session toolset {toolset_version} != {TOOLSET_VERSION}",
        )
    return {
        "session_id": session_id,
        "session_ref": session_ref,
        "toolset_version": toolset_version,
        "toolset_hash": toolset_snapshot_hash(),
        "executor_status": "active",
        "model_calls": 0,
        "tool_steps": 0,
        "inbox_cursor": 0,
    }


def run_one_slice(
    graph: Any,
    *,
    config: dict[str, Any],
    state: dict[str, Any],
    command: Any | None = None,
) -> dict[str, Any]:
    """Run a bounded graph slice; caller must hold session lease."""
    if command is not None:
        result = graph.invoke(command, config=config)
    else:
        result = graph.invoke(state, config=config)
    return result if isinstance(result, dict) else {"raw": result}
