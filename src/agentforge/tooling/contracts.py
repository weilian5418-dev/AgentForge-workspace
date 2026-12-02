"""Internal trusted DTOs for MCP tooling — not HTTP request models."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator

from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText
from agentforge.contracts.providers import DecimalStr
from agentforge.contracts.tools import (
    EffectClass,
    McpProtocolVersion,
    OperationKind,
    OperationStatus,
    TransportKind,
)

ApprovalAuthority = Literal["native_adapter", "platform_tool"]
AuthProfile = Literal["none_local", "static_bearer", "oauth_unsupported"]
UsageCertainty = Literal["known", "estimated", "unknown"]
EffectCertainty = Literal["none", "possible", "confirmed", "unknown"]
SchemaValidationStatus = Literal["ok", "invalid", "unsupported", "too_large"]


class ToolDefinitionSnapshot(ContractModel):
    """Fixed tool definition captured at catalog probe time."""

    original_name: ShortText
    display_name: ShortText
    description: str | None = Field(default=None, max_length=4096)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    annotations: dict[str, Any] = Field(default_factory=dict, max_length=16)
    definition_hash: Sha256Hex

    @field_validator("annotations")
    @classmethod
    def annotations_not_authority(cls, value: dict[str, Any]) -> dict[str, Any]:
        # Hints never become grants; keep for display only.
        return dict(value)


class ToolBindingRecord(ContractModel):
    binding_id: OpaqueId
    server_id: OpaqueId
    snapshot_id: OpaqueId
    original_name: ShortText
    definition_hash: Sha256Hex
    effect_class: EffectClass
    grant_version: int = Field(ge=1, strict=True)
    policy_version: int = Field(ge=1, strict=True)
    max_cost: DecimalStr | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    verified_free: bool = Field(default=False, strict=True)
    active: bool = Field(strict=True)


class McpCallScope(ContractModel):
    """Exact-match scope for a concrete MCP tools/call (opaque to scope_fits)."""

    server_id: OpaqueId
    config_version: int = Field(ge=1, strict=True)
    catalog_hash: Sha256Hex
    tool_binding_id: OpaqueId
    definition_hash: Sha256Hex
    effect_class: EffectClass
    resource_fingerprint: Sha256Hex
    network_policy_hash: Sha256Hex
    credential_version: int | None = Field(default=None, ge=1, strict=True)

    def as_scope_string(self) -> str:
        parts = [
            "mcp.call",
            self.server_id,
            str(self.config_version),
            self.catalog_hash[:16],
            self.tool_binding_id,
            self.definition_hash[:16],
            self.effect_class,
            self.resource_fingerprint[:16],
            self.network_policy_hash[:16],
        ]
        if self.credential_version is not None:
            parts.append(f"cred{self.credential_version}")
        return ":".join(parts)


class ToolInputManifest(ContractModel):
    arguments_hash: Sha256Hex
    argument_keys: list[str] = Field(default_factory=list, max_length=64)
    object_refs: list[OpaqueId] = Field(default_factory=list, max_length=32)
    resource_targets: list[ShortText] = Field(default_factory=list, max_length=32)
    total_input_bytes: int = Field(ge=0, le=64 * 1024, strict=True)


class ToolActionParams(ContractModel):
    """Params embedded in ActionDescriptor for mcp.tools.call."""

    server_id: OpaqueId
    config_version: int = Field(ge=1, strict=True)
    catalog_hash: Sha256Hex
    tool_binding_id: OpaqueId
    original_name: ShortText
    definition_hash: Sha256Hex
    arguments_hash: Sha256Hex
    input_manifest_hash: Sha256Hex
    effect_class: EffectClass
    grant_version: int = Field(ge=1, strict=True)
    network_policy_hash: Sha256Hex
    credential_version: int | None = None
    protocol_version: McpProtocolVersion
    max_result_bytes: int = Field(ge=1, strict=True)
    price_policy_hash: Sha256Hex


class OperationRecord(ContractModel):
    operation_id: OpaqueId
    kind: OperationKind
    status: OperationStatus
    status_version: int = Field(ge=1, strict=True)
    server_id: OpaqueId | None = None
    tool_binding_id: OpaqueId | None = None
    action_digest: Sha256Hex | None = None
    effect_class: EffectClass | None = None
    run_id: OpaqueId | None = None
    attempt_id: OpaqueId | None = None
    error_code: ShortText | None = None


class AttemptRecord(ContractModel):
    attempt_id: OpaqueId
    operation_id: OpaqueId
    attempt_no: int = Field(ge=1, strict=True)
    dispatch_id: OpaqueId | None = None
    armed: bool = Field(strict=True)
    effect_certainty: EffectCertainty = "unknown"


class ResultEnvelope(ContractModel):
    operation_id: OpaqueId
    attempt_id: OpaqueId
    is_error: bool = Field(strict=True)
    effect_certainty: EffectCertainty
    result_bytes_hash: Sha256Hex | None = None
    structured_hash: Sha256Hex | None = None
    manifest_ref: OpaqueId | None = None
    validation_status: SchemaValidationStatus
    truncated: bool = Field(default=False, strict=True)
    content_types: list[ShortText] = Field(default_factory=list, max_length=16)


class UsageFact(ContractModel):
    operation_id: OpaqueId
    attempt_id: OpaqueId | None = None
    certainty: UsageCertainty
    amount: DecimalStr | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    price_version: ShortText | None = None
    source: ShortText


class RegisteredEndpoint(ContractModel):
    url: ShortText
    transport: TransportKind
    network_policy_ref: OpaqueId
    allow_loopback: bool = Field(default=False, strict=True)
    auth_profile: AuthProfile = "none_local"


class CredentialRef(ContractModel):
    credential_ref: OpaqueId
    version: int = Field(ge=1, strict=True)
    auth_profile: AuthProfile
    audience: ShortText | None = None
    status: Literal["active", "revoked", "expired"] = "active"


class SupportMatrixDecision(ContractModel):
    allowed: bool = Field(strict=True)
    code: ShortText
    detail: ShortText


__all__ = [
    "ApprovalAuthority",
    "AttemptRecord",
    "AuthProfile",
    "CredentialRef",
    "EffectCertainty",
    "McpCallScope",
    "OperationRecord",
    "RegisteredEndpoint",
    "ResultEnvelope",
    "SchemaValidationStatus",
    "SupportMatrixDecision",
    "ToolActionParams",
    "ToolBindingRecord",
    "ToolDefinitionSnapshot",
    "ToolInputManifest",
    "UsageCertainty",
    "UsageFact",
]
