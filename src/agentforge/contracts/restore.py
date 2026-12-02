"""Restore / quarantine / upgrade / secret-rotation contracts (D19-12～16)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText
from agentforge.contracts.operations import CompatibilityVector

RESTORE_SCHEMA_VERSION: Literal["1"] = "1"

RestorePlanStatus = Literal["prepared", "blocked", "rejected", "applied_partial", "failed"]
QuarantineDisposition = Literal[
    "quarantined",
    "unknown",
    "observe_only",
    "requires_new_operation",
    "blocked",
]
UpgradeStepStatus = Literal[
    "pending",
    "gated",
    "draining",
    "backup_verifying",
    "migrating",
    "validating",
    "awaiting_resume",
    "completed",
    "failed",
    "skipped",
]
SecretRotationStatus = Literal[
    "prepared",
    "committed",
    "revoking_old",
    "verified",
    "failed",
    "irrecoverable",
]


class RestorePlan(ContractModel):
    plan_id: OpaqueId
    plan_hash: Sha256Hex
    source_snapshot_id: OpaqueId
    target_state_dir: ShortText
    target_database_url_fingerprint: ShortText
    target_port: int | None = Field(default=None, ge=1024, le=65535)
    new_installation_id: OpaqueId | None = None
    new_deployment_id: OpaqueId | None = None
    target_empty_verified: bool = False
    gate_mode: Literal["blocked", "restore"] = "blocked"
    status: RestorePlanStatus = "prepared"
    blockers: list[ShortText] = Field(default_factory=list)
    authorize_restore: bool = False
    schema_version: Literal["1"] = RESTORE_SCHEMA_VERSION


class RestoreObservation(ContractModel):
    observation_id: OpaqueId
    plan_id: OpaqueId
    kind: ShortText
    status: Literal["ok", "blocked", "unknown", "failed"]
    detail: ShortText | None = None


class QuarantineItem(ContractModel):
    item_id: OpaqueId
    source_kind: ShortText
    source_id: OpaqueId
    disposition: QuarantineDisposition
    send_deterministic: bool | None = None
    source_stopped_evidence: ShortText | None = None
    mapped_operation_id: OpaqueId | None = None
    detail: ShortText | None = None


class RestoredEpochView(ContractModel):
    installation_id: OpaqueId
    deployment_id: OpaqueId
    deployment_epoch: int = Field(ge=1)
    restore_epoch: int = Field(ge=1)
    source_may_still_be_online: bool = True
    dispatch_open: bool = False
    legacy_tokens_valid: bool = False
    schema_version: Literal["1"] = RESTORE_SCHEMA_VERSION


class UpgradePlan(ContractModel):
    plan_id: OpaqueId
    plan_hash: Sha256Hex
    from_vector: CompatibilityVector
    to_vector: CompatibilityVector
    steps: list[ShortText] = Field(default_factory=list)
    requires_verified_backup: bool = True
    side_by_side_release: bool = True
    allow_downgrade: bool = False
    allow_stamp_head: bool = False
    allow_inplace_pip: bool = False
    status: UpgradeStepStatus = "pending"
    blockers: list[ShortText] = Field(default_factory=list)
    schema_version: Literal["1"] = RESTORE_SCHEMA_VERSION

    @model_validator(mode="after")
    def _refuse_unsafe_defaults(self) -> UpgradePlan:
        if self.allow_downgrade or self.allow_stamp_head or self.allow_inplace_pip:
            raise ValueError("unsafe upgrade flags must stay false in default plans")
        return self


class SecretRotationPlan(ContractModel):
    rotation_id: OpaqueId
    purpose: ShortText
    secret_ref: ShortText
    key_version: int = Field(ge=1)
    status: SecretRotationStatus = "prepared"
    old_revoked: bool = False
    contains_secret_material: bool = False
    backup_decrypt_key_retained: bool | None = None
    detail: ShortText | None = None
    schema_version: Literal["1"] = RESTORE_SCHEMA_VERSION

    @model_validator(mode="after")
    def _no_secret_payload(self) -> SecretRotationPlan:
        if self.contains_secret_material:
            raise ValueError("rotation plan must not embed secret material")
        return self


class RestoreApplyRequest(ApiInputModel):
    plan_id: OpaqueId
    plan_hash: Sha256Hex
    authorize_restore: bool = False
    allow_drop_existing: bool = False


class UpgradeApplyRequest(ApiInputModel):
    plan_id: OpaqueId
    plan_hash: Sha256Hex
    authorize_migrate: bool = False
