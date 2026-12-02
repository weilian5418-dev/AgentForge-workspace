"""Install / upgrade / maintenance contracts (D19-01 / D19-04)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText

OPERATIONS_SCHEMA_VERSION: Literal["1"] = "1"

SupportStatus = Literal[
    "supported",
    "unsupported",
    "unknown",
    "unavailable",
    "blocked",
    "n_a",
]
GateMode = Literal["open", "drain", "blocked", "maintenance", "restore"]
CompatDecision = Literal["compatible", "blocked", "unknown", "unsupported"]


class CompatibilityVector(ContractModel):
    """Multi-schema version vector — app revision alone is never enough."""

    package_version: ShortText
    build_id: OpaqueId | None = None
    python_version: ShortText
    platform: ShortText
    config_schema_version: ShortText = "1"
    app_alembic_revision: OpaqueId
    queue_schema_version: ShortText | None = None
    graph_checkpointer_version: ShortText | None = None
    serde_version: ShortText | None = None
    index_schema_version: ShortText | None = None
    template_format_version: ShortText | None = None
    tool_protocol_version: ShortText | None = None
    builtin_engine_version: ShortText | None = None
    ticket_protocol_version: ShortText | None = None
    deployment_epoch: int = Field(default=1, ge=1)
    adapter_evidence_versions: dict[str, str] = Field(default_factory=dict)
    schema_version: Literal["1"] = OPERATIONS_SCHEMA_VERSION


class ReleaseArtifact(ContractModel):
    filename: ShortText
    sha256: Sha256Hex
    kind: Literal["wheel", "wheelhouse_index", "sbom", "license", "manifest"] = "wheel"
    size_bytes: int | None = Field(default=None, ge=0)


class ReleaseManifest(ContractModel):
    release_id: OpaqueId
    package_version: ShortText
    source_commit: ShortText | None = None
    source_dirty: bool = False
    source_archive_hash: Sha256Hex | None = None
    python_requires: ShortText = ">=3.13,<3.14"
    platform_tags: list[ShortText] = Field(default_factory=list)
    lockfile_hash: Sha256Hex | None = None
    artifacts: list[ReleaseArtifact] = Field(default_factory=list)
    optional_features: list[ShortText] = Field(default_factory=list)
    target_alembic_revision: OpaqueId
    compatibility: CompatibilityVector
    product_support: dict[str, SupportStatus] = Field(default_factory=dict)
    runner_image_digest: ShortText | None = None
    local_image_id: ShortText | None = None
    license_notes: ShortText | None = None
    contains_secrets: bool = False
    contains_state_dir: bool = False
    schema_version: Literal["1"] = OPERATIONS_SCHEMA_VERSION

    @model_validator(mode="after")
    def _reject_secret_or_state_payload(self) -> ReleaseManifest:
        if self.contains_secrets or self.contains_state_dir:
            raise ValueError("release must not embed secrets or .agentforge state")
        if self.source_dirty and self.source_archive_hash is None:
            raise ValueError("dirty source tree requires sourceArchiveHash of full snapshot")
        return self


class CompatibilityReport(ContractModel):
    decision: CompatDecision
    reasons: list[ShortText] = Field(default_factory=list)
    vector: CompatibilityVector
    installed_equals_usable: bool = False
    detail: ShortText | None = None


class MaintenanceGateView(ContractModel):
    installation_id: OpaqueId
    deployment_id: OpaqueId
    deployment_epoch: int = Field(ge=1)
    mode: GateMode
    reason: ShortText | None = None
    maintenance_operation_id: OpaqueId | None = None
    requires_explicit_resume: bool = True
    restore_marker: bool = False
    updated_at: str
    schema_version: Literal["1"] = OPERATIONS_SCHEMA_VERSION


class InstallationAnchor(ContractModel):
    installation_id: OpaqueId
    deployment_id: OpaqueId
    deployment_epoch: int = Field(ge=1)
    created_at: str
    state_root: ShortText
    release_id: OpaqueId | None = None
    initialized: bool = False


class InstallPrepareRequest(ApiInputModel):
    target_state_dir: ShortText
    release_id: OpaqueId | None = None
    allow_network: bool = False
    install_system_service: bool = False


class InstallPrepareResult(ContractModel):
    ok: bool
    blockers: list[ShortText] = Field(default_factory=list)
    warnings: list[ShortText] = Field(default_factory=list)
    python_version: ShortText
    platform: ShortText
    target_state_dir: ShortText
    disk_free_bytes: int | None = None
    note: ShortText | None = None
