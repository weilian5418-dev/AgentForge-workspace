"""Internal builtin executor DTOs (D17)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText, UtcDateTime

BuiltinSessionStatus = Literal[
    "created",
    "active",
    "waiting",
    "quiescing",
    "stopped",
    "closed",
    "needs_reconciliation",
    "failed",
]
BuiltinStepKind = Literal["model", "tool", "finish", "wait", "summary"]
BuiltinStepStatus = Literal[
    "prepared",
    "dispatched",
    "succeeded",
    "failed",
    "waiting",
    "unknown",
    "canceled",
]
BuiltinInboxStatus = Literal["received", "queued", "consumed", "rejected"]


class BuiltinSessionView(ContractModel):
    session_id: OpaqueId
    session_ref: OpaqueId
    instance_id: OpaqueId
    workspace_id: OpaqueId
    environment_id: OpaqueId
    profile_id: OpaqueId
    profile_config_version: int = Field(ge=1, strict=True)
    instance_attempt_id: OpaqueId | None = None
    execution_generation: int = Field(ge=1, strict=True)
    worker_epoch: int = Field(ge=0, strict=True)
    status: BuiltinSessionStatus
    engine: ShortText
    toolset_version: ShortText
    framework_fingerprint: ShortText
    created_at: UtcDateTime
    updated_at: UtcDateTime


class BuiltinStepView(ContractModel):
    step_id: OpaqueId
    session_id: OpaqueId
    logical_step_id: OpaqueId
    kind: BuiltinStepKind
    status: BuiltinStepStatus
    request_hash: Sha256Hex
    model_call_id: OpaqueId | None = None
    tool_operation_ref: OpaqueId | None = None
    graph_tool_call_id: ShortText | None = None
    error_code: ShortText | None = None


class BuiltinInboxReceipt(ContractModel):
    inbox_id: OpaqueId
    session_id: OpaqueId
    delivery_id: OpaqueId
    receipt_ref: OpaqueId
    message_type: ShortText
    status: BuiltinInboxStatus


class BuiltinContextFragment(ContractModel):
    fragment_id: OpaqueId
    source_kind: Literal[
        "system_policy",
        "user_goal",
        "role_message",
        "file_snippet",
        "tool_result",
        "summary",
        "tool_definition",
    ]
    source_ref: OpaqueId | None = None
    source_version: ShortText | None = None
    content_hash: Sha256Hex
    byte_count: int = Field(ge=0, strict=True)
    purpose: ShortText


class BuiltinContextManifest(ContractModel):
    manifest_id: OpaqueId
    session_id: OpaqueId | None = None
    grant_id: OpaqueId
    provider_id: OpaqueId
    provider_config_version: int = Field(ge=1, strict=True)
    fragments: list[BuiltinContextFragment] = Field(default_factory=list, max_length=256)
    toolset_hash: Sha256Hex | None = None
    created_at: UtcDateTime


class NormalizedToolCall(ContractModel):
    id: ShortText
    name: ShortText
    arguments: dict[str, Any] = Field(default_factory=dict)


class ModelToolDefinition(ContractModel):
    name: ShortText
    description: ShortText
    input_schema: dict[str, Any] = Field(default_factory=dict)


class ModelCompletionStructured(ContractModel):
    text: str = Field(default="", max_length=200_000)
    finish_reason: ShortText | None = None
    tool_calls: list[NormalizedToolCall] = Field(default_factory=list, max_length=16)
    provider_request_id: ShortText | None = None
    structured_result_version: int = Field(default=1, ge=1, strict=True)
