"""Lifecycle / cleanup contracts (D18-15～17)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText

LIFECYCLE_SCHEMA_VERSION: Literal["1"] = "1"

ResourceKind = Literal[
    "object",
    "derived_generation",
    "log",
    "trace",
    "checkpoint",
    "workspace",
    "backup",
    "unknown",
]
CleanupDecision = Literal[
    "delete_candidate",
    "protected",
    "needs_review",
    "out_of_scope",
]
PinKind = Literal["backup", "read", "hold", "manual"]
ReferenceCoverage = Literal["complete", "incomplete", "unknown"]
CleanupOpStatus = Literal[
    "preview",
    "approved",
    "marking",
    "deleting",
    "completed",
    "failed",
    "partial",
]


class StorageResourceRef(ContractModel):
    resource_kind: ResourceKind
    resource_id: OpaqueId | None = None
    object_hash: Sha256Hex | None = None
    owner_proof: ShortText | None = None
    absolute_root: ShortText | None = None


class CleanupItemView(ContractModel):
    resource_kind: ResourceKind
    resource_id: OpaqueId | None = None
    object_hash: Sha256Hex | None = None
    decision: CleanupDecision
    reasons: list[ShortText] = Field(default_factory=list)
    estimated_bytes: int | None = Field(default=None, ge=0)


class CleanupPreviewRequest(ApiInputModel):
    policy_version: ShortText = "retention-v1"
    scope: ShortText = "platform_derived"
    dry_run: bool = True


class CleanupPreviewView(ContractModel):
    preview_id: OpaqueId
    preview_hash: Sha256Hex
    dry_run: bool = True
    policy_version: ShortText
    physical_delete_allowed: bool = False
    reference_coverage: ReferenceCoverage
    items: list[CleanupItemView]
    candidate_state_mutated: bool = False
    schema_version: Literal["1"] = LIFECYCLE_SCHEMA_VERSION


class CleanupApplyRequest(ApiInputModel):
    preview_id: OpaqueId
    preview_hash: Sha256Hex
    policy_version: ShortText
    byte_limit: int | None = Field(default=None, ge=0)
    approve: bool = False
    allow_physical_delete: bool = False


class CleanupOperationView(ContractModel):
    operation_id: OpaqueId
    status: CleanupOpStatus
    preview_id: OpaqueId
    preview_hash: Sha256Hex
    deleted: list[ShortText] = Field(default_factory=list)
    protected: list[ShortText] = Field(default_factory=list)
    failed: list[dict[str, Any]] = Field(default_factory=list)
    bytes_deleted: int = Field(default=0, ge=0)
    candidate_state_mutated: bool = False
    detail: ShortText | None = None


class ResourcePinView(ContractModel):
    pin_id: OpaqueId
    pin_kind: PinKind
    roots: list[StorageResourceRef]
    pin_version: int = Field(ge=1)
    expires_at: str | None = None
    created_by: ShortText
