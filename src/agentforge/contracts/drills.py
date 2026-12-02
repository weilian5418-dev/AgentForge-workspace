"""Restore drill / RPO-RTO contracts (D19-18). Draft until real drills measured."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText

DRILL_SCHEMA_VERSION: Literal["1"] = "1"

DrillStatus = Literal[
    "planned",
    "running",
    "passed",
    "partial",
    "failed",
    "not_measured",
]


class RecoveryTiming(ContractModel):
    incident_declared_at: str | None = None
    restore_requested_at: str | None = None
    data_readable_at: str | None = None
    control_ready_at: str | None = None
    reconciliation_completed_at: str | None = None
    dispatch_reopened_at: str | None = None


class RecoveryObjectives(ContractModel):
    """Actual measured windows — never fill 0 when unmeasured."""

    rpo_seconds: int | None = Field(default=None, ge=0)
    rto_dispatch_seconds: int | None = Field(default=None, ge=0)
    rto_data_readable_seconds: int | None = Field(default=None, ge=0)
    rto_control_ready_seconds: int | None = Field(default=None, ge=0)
    measured: bool = False
    unknown_reasons: list[ShortText] = Field(default_factory=list)
    reference_only: bool = True
    approval_status: Literal["draft", "approved"] = "draft"

    @model_validator(mode="after")
    def _draft_not_measured_as_pass(self) -> RecoveryObjectives:
        if self.approval_status == "draft" and self.measured:
            raise ValueError("draft goals cannot be marked measured=true")
        if not self.measured:
            if self.rpo_seconds == 0 or self.rto_dispatch_seconds == 0:
                raise ValueError("unmeasured objectives must not use 0 as success")
        return self


class RestoreDrillReport(ContractModel):
    drill_id: OpaqueId
    source_snapshot_id: OpaqueId | None = None
    source_manifest_hash: Sha256Hex | None = None
    target_state_dir: ShortText
    status: DrillStatus
    backup_exit_zero_alone: bool = False
    checks: dict[str, ShortText] = Field(default_factory=dict)
    timing: RecoveryTiming = Field(default_factory=RecoveryTiming)
    objectives: RecoveryObjectives
    dispatch_opened: bool = False
    external_product_authorized: bool = False
    detail: ShortText | None = None
    schema_version: Literal["1"] = DRILL_SCHEMA_VERSION

    @model_validator(mode="after")
    def _exit_zero_not_pass(self) -> RestoreDrillReport:
        if self.backup_exit_zero_alone and self.status == "passed":
            raise ValueError("pg_dump/pg_restore exit=0 alone cannot mark drill passed")
        if self.dispatch_opened and self.status in {"planned", "running"}:
            raise ValueError("dispatch must stay closed during default drill")
        return self
