"""Public MCP tooling contracts (D16 / BE-18) — registration and call surface."""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import Field, field_validator, model_validator

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText, UtcDateTime
from agentforge.contracts.providers import DecimalStr

TransportKind = Literal["streamable_http", "stdio"]
EffectClass = Literal["read", "reversible_write", "external_write", "unknown"]
ServerStatus = Literal["draft", "enabled", "disabled"]
CatalogStatus = Literal["pending_review", "active", "stale", "rejected"]
OperationKind = Literal["probe", "call", "reconcile", "close"]
OperationStatus = Literal[
    "prepared",
    "awaiting_decision",
    "approved",
    "rejected",
    "queued",
    "claimed",
    "dispatch_armed",
    "running",
    "succeeded",
    "failed",
    "canceled",
    "unknown",
    "blocked",
]
ApprovalAuthority = Literal["native_adapter", "platform_tool"]
McpProtocolVersion = Literal["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]

SUPPORTED_TRANSPORTS: frozenset[str] = frozenset({"streamable_http", "stdio"})
PRIMARY_PROTOCOL: McpProtocolVersion = "2025-11-25"


class McpTimeouts(ContractModel):
    connect_seconds: int = Field(default=10, ge=1, le=120, strict=True)
    initialize_seconds: int = Field(default=30, ge=1, le=300, strict=True)
    list_tools_seconds: int = Field(default=30, ge=1, le=300, strict=True)
    call_seconds: int = Field(default=60, ge=1, le=600, strict=True)
    wall_deadline_seconds: int = Field(default=120, ge=1, le=900, strict=True)


class McpStreamableHttpEndpoint(ContractModel):
    url: ShortText
    network_policy_ref: OpaqueId
    allow_loopback: bool = Field(default=False, strict=True)

    @field_validator("url")
    @classmethod
    def no_userinfo_or_fragment(cls, value: str) -> str:
        lowered = value.strip()
        if "://" not in lowered:
            raise ValueError("endpoint URL must include a scheme")
        if "@" in lowered.split("://", 1)[1].split("/", 1)[0]:
            raise ValueError("URL userinfo is not allowed")
        if "#" in lowered:
            raise ValueError("URL fragment is not allowed")
        return lowered


class McpStdioExecutionRef(ContractModel):
    execution_profile_ref: OpaqueId
    profile_version: int = Field(ge=1, strict=True)


class McpServerConfigCreateRequest(ApiInputModel):
    """Register a draft server config — does not connect or launch."""

    display_name: ShortText
    transport: TransportKind
    endpoint: McpStreamableHttpEndpoint | None = None
    stdio: McpStdioExecutionRef | None = None
    credential_ref: OpaqueId | None = None
    expected_protocols: list[McpProtocolVersion] = Field(
        default_factory=lambda: [PRIMARY_PROTOCOL],
        min_length=1,
        max_length=4,
    )
    timeouts: McpTimeouts = Field(default_factory=McpTimeouts)
    enabled: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def transport_fields(self) -> Self:
        if self.transport == "streamable_http":
            if self.endpoint is None:
                raise ValueError("streamable_http requires endpoint")
            if self.stdio is not None:
                raise ValueError("streamable_http cannot include stdio profile")
        if self.transport == "stdio":
            if self.stdio is None:
                raise ValueError("stdio requires execution profile ref")
            if self.endpoint is not None:
                raise ValueError("stdio cannot include HTTP endpoint")
        # Clients cannot choose approval authority or inject headers/command.
        return self


class McpServerSummary(ContractModel):
    server_id: OpaqueId
    display_name: ShortText
    transport: TransportKind
    status: ServerStatus
    config_version: int = Field(ge=1, strict=True)
    config_hash: Sha256Hex
    catalog_status: CatalogStatus | None = None
    supported_protocols: list[McpProtocolVersion] = Field(default_factory=list, max_length=4)


class McpServerListResponse(ContractModel):
    items: list[McpServerSummary] = Field(default_factory=list, max_length=100)
    next_cursor: str | None = Field(default=None, max_length=512)


class McpToolDefinitionView(ContractModel):
    original_name: ShortText
    display_name: ShortText
    description: str | None = Field(default=None, max_length=4096)
    definition_hash: Sha256Hex
    annotations: dict[str, Any] = Field(default_factory=dict, max_length=16)
    has_output_schema: bool = Field(strict=True)


class McpCatalogSnapshotView(ContractModel):
    snapshot_id: OpaqueId
    server_id: OpaqueId
    config_version: int = Field(ge=1, strict=True)
    catalog_hash: Sha256Hex
    protocol_version: McpProtocolVersion
    status: CatalogStatus
    tools: list[McpToolDefinitionView] = Field(default_factory=list, max_length=256)
    created_at: UtcDateTime


class McpToolActivationItem(ApiInputModel):
    original_name: ShortText
    definition_hash: Sha256Hex
    effect_class: EffectClass
    max_cost: DecimalStr | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    verified_free: bool = Field(default=False, strict=True)


class McpCatalogActivateRequest(ApiInputModel):
    expected_config_version: int = Field(ge=1, strict=True)
    expected_catalog_hash: Sha256Hex
    tools: list[McpToolActivationItem] = Field(min_length=1, max_length=64)


class McpToolPrepareRequest(ApiInputModel):
    run_id: OpaqueId
    tool_binding_id: OpaqueId
    arguments: dict[str, Any] = Field(default_factory=dict)
    expected_plan_version: int = Field(ge=1, strict=True)
    expected_assignment_version: int = Field(ge=1, strict=True)
    expected_status_version: int = Field(ge=0, strict=True)
    attempt_id: OpaqueId | None = None

    @field_validator("arguments")
    @classmethod
    def bounded_arguments(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > 64:
            raise ValueError("At most 64 argument keys are allowed")
        return value


class McpToolDecisionRequest(ApiInputModel):
    decision: Literal["approve", "reject"]
    expected_action_digest: Sha256Hex
    expected_status_version: int = Field(ge=0, strict=True)
    note: str | None = Field(default=None, max_length=512)


class McpOperationView(ContractModel):
    operation_id: OpaqueId
    kind: OperationKind
    status: OperationStatus
    status_version: int = Field(ge=1, strict=True)
    server_id: OpaqueId | None = None
    tool_binding_id: OpaqueId | None = None
    action_digest: Sha256Hex | None = None
    effect_class: EffectClass | None = None
    run_id: OpaqueId | None = None
    error_code: ShortText | None = None
    result_available: bool = Field(strict=True)


class McpCancelRequest(ApiInputModel):
    reason: str | None = Field(default=None, max_length=512)


class McpCancelResponse(ContractModel):
    operation_id: OpaqueId
    status: OperationStatus
    status_version: int = Field(ge=1, strict=True)
    cancel_requested: bool = Field(strict=True)
    disposition: Literal["unsent", "known_failure", "unknown", "canceled"]


class McpReconcileRequest(ApiInputModel):
    note: str | None = Field(default=None, max_length=512)


class McpReconcileResponse(ContractModel):
    operation_id: OpaqueId
    status: OperationStatus
    disposition: Literal["unsent", "known_failure", "unknown", "canceled"]
    note: ShortText


def validate_support_matrix(
    *,
    transport: str,
    protocols: list[str],
    approval_authority: str | None = None,
    command: Any | None = None,
    headers: Any | None = None,
    env: Any | None = None,
) -> None:
    """Reject unsupported transports/protocols and client-injected execution knobs."""
    if transport not in SUPPORTED_TRANSPORTS:
        raise ValueError(f"Unsupported transport: {transport}")
    if transport == "stdio":
        # Declared in matrix but may be blocked at runtime without verified backend.
        pass
    if not protocols:
        raise ValueError("At least one expected protocol is required")
    for proto in protocols:
        if proto not in {"2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"}:
            raise ValueError(f"Unsupported protocol: {proto}")
    if command is not None:
        raise ValueError("Arbitrary command is not allowed; use a registered execution profile")
    if headers is not None:
        raise ValueError("Client-supplied headers are not allowed")
    if env is not None:
        raise ValueError("Client-supplied environment overrides are not allowed")
    if approval_authority is not None and approval_authority not in {
        "native_adapter",
        "platform_tool",
    }:
        raise ValueError("Unknown approval authority")
    if approval_authority == "native_adapter":
        raise ValueError("MCP platform tools use platform_tool authority only")
    # Clients must not choose authority; omitting it is correct for HTTP bodies.
