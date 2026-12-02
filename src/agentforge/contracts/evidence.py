"""Evidence graph / export contracts (D18-01 / D18-05 / D18-06)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText
from agentforge.contracts.observability import CorrelationContext, CoverageStatus

EvidenceEntityKind = Literal[
    "run",
    "plan",
    "assignment",
    "instance",
    "native_session",
    "attempt",
    "message",
    "delivery",
    "protocol",
    "approval",
    "action",
    "operation",
    "stop",
    "candidate_set",
    "candidate",
    "validation",
    "review",
    "rework",
    "release",
    "integration",
    "check",
    "manifest",
    "acceptance",
    "event",
    "log",
    "admin_audit",
    "builtin_session",
    "template",
    "retrieval",
    "mcp",
    "unknown",
]

LinkStatus = Literal["present", "missing", "legacy_unlinked", "unsupported", "hidden"]
ExportStatus = Literal["pending", "ready", "failed", "revoked"]
BodyPermission = Literal["metadata_only", "authorized_bodies", "denied"]

EVIDENCE_SCHEMA_VERSION: Literal["1"] = "1"
DEFAULT_PAGE_LIMIT = 100
MAX_PAGE_LIMIT = 500
MAX_EXPAND_DEPTH = 4
MAX_EXPORT_BYTES = 16 * 1024 * 1024


class EvidenceRef(ContractModel):
    kind: EvidenceEntityKind
    id: OpaqueId
    project_id: OpaqueId | None = None
    run_id: OpaqueId | None = None
    version: int | None = Field(default=None, ge=1)
    content_hash: Sha256Hex | None = None


class EvidenceEdge(ContractModel):
    from_ref: EvidenceRef
    to_ref: EvidenceRef
    relation: ShortText
    link_status: LinkStatus = "present"
    detail: ShortText | None = None


class EvidenceNode(ContractModel):
    ref: EvidenceRef
    status: ShortText | None = None
    status_version: int | None = Field(default=None, ge=1)
    summary: dict[str, Any] = Field(default_factory=dict)
    gaps: list[ShortText] = Field(default_factory=list)
    link_status: LinkStatus = "present"


class SnapshotWatermark(ContractModel):
    source: ShortText
    last_sequence: int | None = Field(default=None, ge=0)
    status_version: int | None = Field(default=None, ge=1)
    as_of: str | None = None
    schema_version: ShortText | None = None


class EvidenceGap(ContractModel):
    code: ShortText
    message: ShortText
    ref: EvidenceRef | None = None
    impact: ShortText | None = None


class EvidenceTimelineEntry(ContractModel):
    occurred_at: str | None = None
    sequence: int | None = Field(default=None, ge=0)
    kind: EvidenceEntityKind | ShortText
    ref: EvidenceRef | None = None
    summary: ShortText
    authority: Literal["business_fact", "evidence_projection", "runtime_observation"] = (
        "business_fact"
    )
    unknown_interval: bool = False


class EvidencePage(ContractModel):
    nodes: list[EvidenceNode]
    edges: list[EvidenceEdge]
    gaps: list[EvidenceGap] = Field(default_factory=list)
    watermarks: list[SnapshotWatermark] = Field(default_factory=list)
    depth: int = Field(default=0, ge=0, le=MAX_EXPAND_DEPTH)
    next_cursor: ShortText | None = None
    truncated: bool = False
    coverage: CoverageStatus = "implemented"


class FailureEvidenceView(ContractModel):
    root: EvidenceRef
    correlation: CorrelationContext | None = None
    timeline: list[EvidenceTimelineEntry]
    nodes: list[EvidenceNode]
    edges: list[EvidenceEdge]
    gaps: list[EvidenceGap]
    watermarks: list[SnapshotWatermark]
    recovery_hints: list[ShortText] = Field(default_factory=list)
    full_t0_satisfied: bool = False
    projection_version: str = "evidence-projection-v1"
    redaction_policy_version: str = "redaction-v1"


class EvidenceExportRequest(ApiInputModel):
    run_id: OpaqueId
    include_bodies: bool = False
    redaction_policy_version: str = "redaction-v1"
    reason: ShortText | None = None
    idempotency_key: OpaqueId | None = None


class EvidenceBundleManifest(ContractModel):
    bundle_id: OpaqueId
    run_id: OpaqueId
    project_id: OpaqueId
    manifest_hash: Sha256Hex
    object_refs: list[dict[str, Any]] = Field(default_factory=list)
    watermarks: list[SnapshotWatermark] = Field(default_factory=list)
    gaps: list[EvidenceGap] = Field(default_factory=list)
    projection_version: str
    redaction_policy_version: str
    body_permission: BodyPermission
    schema_version: Literal["1"] = EVIDENCE_SCHEMA_VERSION
    generated_at: str
    generator: ShortText
    complete: bool = False
    missing_object_count: int = Field(default=0, ge=0)


class EvidenceExportView(ContractModel):
    export_id: OpaqueId
    status: ExportStatus
    bundle: EvidenceBundleManifest | None = None
    download_ref: OpaqueId | None = None
    error: ShortText | None = None
