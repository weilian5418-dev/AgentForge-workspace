"""Backup / snapshot / retention contracts (D19-08～11)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText
from agentforge.contracts.operations import CompatibilityVector

BACKUP_SCHEMA_VERSION: Literal["1"] = "1"

BackupStatus = Literal[
    "planning",
    "freezing",
    "dumping",
    "encrypting",
    "verifying",
    "verified",
    "partial",
    "failed",
    "unavailable",
]
StorageBackendKind = Literal["local_directory", "unavailable", "unsupported"]
RetentionAction = Literal["keep", "candidate_delete", "blocked"]


class BackupObjectRef(ContractModel):
    object_hash: Sha256Hex
    source_module: ShortText
    source_id: OpaqueId | None = None


class BackupInventory(ContractModel):
    inventory_id: OpaqueId
    installation_id: OpaqueId | None = None
    deployment_epoch: int = Field(default=1, ge=1)
    frozen_at: str
    watermark: ShortText | None = None
    compatibility: CompatibilityVector
    database_names: list[ShortText] = Field(default_factory=list)
    object_refs: list[BackupObjectRef] = Field(default_factory=list)
    pin_ids: list[OpaqueId] = Field(default_factory=list)
    workspace_snapshot_ids: list[OpaqueId] = Field(default_factory=list)
    excluded: list[ShortText] = Field(default_factory=list)
    unsupported: list[ShortText] = Field(default_factory=list)
    missing_providers: list[ShortText] = Field(default_factory=list)
    reference_coverage: Literal["complete", "incomplete", "unknown"] = "unknown"
    schema_version: Literal["1"] = BACKUP_SCHEMA_VERSION


class WorkspaceSnapshotView(ContractModel):
    snapshot_id: OpaqueId
    workspace_id: OpaqueId | None = None
    method: Literal["git_bundle", "dirty_snapshot", "unsupported"]
    content_hash: Sha256Hex | None = None
    bundle_path: ShortText | None = None
    excludes_secrets: bool = True
    portable: bool = False
    detail: ShortText | None = None
    schema_version: Literal["1"] = BACKUP_SCHEMA_VERSION


class DatabaseArchiveView(ContractModel):
    archive_id: OpaqueId
    database_name: ShortText
    tool: ShortText
    tool_version: ShortText | None = None
    server_version: ShortText | None = None
    format: Literal["custom", "directory", "plain", "unavailable"] = "custom"
    sha256: Sha256Hex | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    role_requirements: list[ShortText] = Field(default_factory=list)
    passwords_exported: bool = False
    verified: bool = False
    detail: ShortText | None = None


class BackupSnapshotView(ContractModel):
    snapshot_id: OpaqueId
    status: BackupStatus
    inventory_id: OpaqueId | None = None
    cutoff_at: str | None = None
    ciphertext_manifest_hash: Sha256Hex | None = None
    storage_backend: StorageBackendKind = "unavailable"
    storage_uri: ShortText | None = None
    key_ref: ShortText | None = None
    trust_root_ref: ShortText | None = None
    parent_snapshot_id: OpaqueId | None = None
    verified: bool = False
    partial: bool = False
    detail: ShortText | None = None
    schema_version: Literal["1"] = BACKUP_SCHEMA_VERSION

    @model_validator(mode="after")
    def _partial_not_latest_good(self) -> BackupSnapshotView:
        if self.partial and self.status == "verified":
            raise ValueError("partial snapshot cannot be status=verified")
        return self


class BackupPolicyView(ContractModel):
    policy_id: OpaqueId
    policy_version: ShortText
    daily_enabled: bool = False
    pre_upgrade_required: bool = True
    max_concurrent: int = Field(default=1, ge=1, le=1)
    timezone: ShortText = "UTC"
    retain_verified_days: int = Field(default=7, ge=1)
    retain_minimum_verified: int = Field(default=1, ge=1)
    schedule_authorized: bool = False
    last_verified_snapshot_id: OpaqueId | None = None
    last_success_at: str | None = None
    last_failure_reason: ShortText | None = None
    schema_version: Literal["1"] = BACKUP_SCHEMA_VERSION


class BackupRetentionPreviewItem(ContractModel):
    snapshot_id: OpaqueId
    action: RetentionAction
    reasons: list[ShortText] = Field(default_factory=list)


class BackupRetentionPreview(ContractModel):
    policy_id: OpaqueId
    items: list[BackupRetentionPreviewItem]
    physical_delete_allowed: bool = False
    note: ShortText = "preview only — does not delete snapshots"


class EncryptStreamRequest(ApiInputModel):
    backend: StorageBackendKind = "local_directory"
    key_ref: ShortText
    source_path: ShortText
    dest_path: ShortText


class BackupPlanRequest(ApiInputModel):
    installation_id: OpaqueId | None = None
    authorize_database_dump: bool = False
    authorize_external_upload: bool = False
    include_workspaces: bool = True
