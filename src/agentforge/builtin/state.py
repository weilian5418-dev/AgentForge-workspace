"""Bounded builtin graph state (D17-09)."""

from __future__ import annotations

from typing import Annotated, Any, NotRequired, TypedDict

from langgraph.graph.message import add_messages


class BuiltinAgentState(TypedDict):
    messages: Annotated[list[Any], add_messages]
    session_id: str
    session_ref: str
    logical_step: NotRequired[str]
    context_manifest_ref: NotRequired[str | None]
    pending_action_ref: NotRequired[str | None]
    inbox_cursor: NotRequired[int]
    executor_status: NotRequired[str]
    model_calls: NotRequired[int]
    tool_steps: NotRequired[int]
    # Never store secrets / isTrusted elevation flags here.
