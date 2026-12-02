"""Versioned retrieval / context-handoff contracts (D14)."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import (
    OpaqueId,
    RelativePath,
    Sha256Hex,
    ShortText,
    UtcDateTime,
)
from agentforge.contracts.documents import ApprovedScope

RETRIEVAL_SCHEMA_VERSION: Literal["1"] = "1"

SourceSnapshotKind = Literal[
    "baseline",
    "candidate",
    "integration",
    "document_bundle",
    "upload",
    "web_snapshot",
    "workspace_point",
]
IndexGenerationStatus = Literal[
    "preparing",
    "building",
    "ready",
    "partial",
    "failed",
    "superseded",
    "dropped",
]
RetrievalOperationKind = Literal[
    "capture_source",
    "build_index",
    "rebuild_index",
    "search",
    "read_slice",
    "build_pack",
    "summarize",
    "transfer",
]
RetrievalOperationStatus = Literal[
    "accepted",
    "prepared",
    "dispatching",
    "succeeded",
    "failed",
    "unknown",
    "needs_reconciliation",
    "canceled",
]
SearchMode = Literal["path", "literal", "symbol"]
ActorKind = Literal["user", "agent", "worker"]
ReadScopeKind = Literal["file", "directory"]
SliceUnit = Literal["byte", "line", "page", "symbol"]
EvidenceStatus = Literal[
    "verified",
    "not_verified",
    "not_run",
    "unavailable",
    "legacy_incomplete",
]
CoverageQuality = Literal["complete", "partial", "text_only", "excluded", "unavailable"]
SummaryStrategy = Literal["extractive_v1", "model_authorized_v1"]


class ReadScopeSpec(ContractModel):
    """Explicit read scope — never infer directory grant from bare RelativePath."""

    kind: ReadScopeKind
    path: ApprovedScope

    @model_validator(mode="before")
    @classmethod
    def normalize_directory_path(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        kind = data.get("kind")
        raw_path = data.get("path")
        if raw_path is None:
            raw_path = data.get("Path")
            kind = kind or data.get("Kind")
        if kind == "directory" and isinstance(raw_path, str) and not raw_path.endswith(("/", "\\")):
            return {**data, "path": f"{raw_path}/"}
        if kind == "file" and isinstance(raw_path, str) and raw_path.endswith(("/", "\\")):
            raise ValueError("file read scope must not end with '/'")
        return data


class SliceRange(ContractModel):
    unit: SliceUnit
    start: int = Field(ge=0, strict=True)
    end: int = Field(ge=0, strict=True)
    start_line: int | None = Field(default=None, ge=1, strict=True)
    end_line: int | None = Field(default=None, ge=1, strict=True)
    page_index: int | None = Field(default=None, ge=1, strict=True)
    symbol_key: ShortText | None = None

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end < self.start:
            raise ValueError("end must be >= start")
        if (
            self.start_line is not None
            and self.end_line is not None
            and self.end_line < self.start_line
        ):
            raise ValueError("endLine must be >= startLine")
        return self


class CoverageSummary(ContractModel):
    quality: CoverageQuality
    reason_code: ShortText | None = None
    scanned_files: int = Field(default=0, ge=0, strict=True)
    matched_files: int = Field(default=0, ge=0, strict=True)
    truncated: bool = Field(default=False, strict=True)
    evidence_status: EvidenceStatus = "not_verified"
    status_semantics: Literal["current", "legacy"] = "current"


class SourceFileEntry(ContractModel):
    file_id: OpaqueId
    relative_path: RelativePath
    content_hash: Sha256Hex
    size: int = Field(ge=0, le=64 * 1024 * 1024, strict=True)
    media_type: ShortText
    mode: ShortText = "100644"
    origin_ref: OpaqueId | None = None


class SourceSnapshot(ContractModel):
    schema_version: Literal["1"] = RETRIEVAL_SCHEMA_VERSION
    source_snapshot_id: OpaqueId
    source_kind: SourceSnapshotKind
    project_id: OpaqueId
    environment_id: OpaqueId | None = None
    baseline_id: OpaqueId | None = None
    candidate_id: OpaqueId | None = None
    integration_version_id: OpaqueId | None = None
    document_bundle_id: OpaqueId | None = None
    upload_id: OpaqueId | None = None
    workspace_id: OpaqueId | None = None
    attempt_id: OpaqueId | None = None
    execution_generation: int | None = Field(default=None, ge=1, strict=True)
    manifest_object_ref: OpaqueId | None = None
    manifest_hash: Sha256Hex
    source_binding_hash: Sha256Hex
    snapshot_policy_version: ShortText = "source-policy-v1"
    read_classification: ShortText = "project_internal"
    evidence_status: EvidenceStatus = "not_verified"
    files: list[SourceFileEntry] = Field(default_factory=list, max_length=5000)

    @model_validator(mode="after")
    def identity_fields(self) -> Self:
        if self.source_kind == "baseline" and self.baseline_id is None:
            raise ValueError("baseline snapshot requires baselineId")
        if self.source_kind == "candidate" and self.candidate_id is None:
            raise ValueError("candidate snapshot requires candidateId")
        if self.source_kind == "integration" and self.integration_version_id is None:
            raise ValueError("integration snapshot requires integrationVersionId")
        if self.source_kind == "document_bundle" and self.document_bundle_id is None:
            raise ValueError("document_bundle snapshot requires documentBundleId")
        paths = [f.relative_path for f in self.files]
        if len(set(paths)) != len(paths):
            raise ValueError("SourceSnapshot file paths must be unique")
        return self


class IndexGeneration(ContractModel):
    generation_id: OpaqueId
    source_snapshot_id: OpaqueId
    source_manifest_hash: Sha256Hex
    extractor_profile_hash: Sha256Hex
    parser_profile_hash: Sha256Hex
    index_policy_hash: Sha256Hex
    status: IndexGenerationStatus
    coverage: CoverageSummary
    materialization_ref: OpaqueId | None = None
    completed_at: UtcDateTime | None = None


class RetrievalActor(ContractModel):
    actor_kind: ActorKind
    principal_id: OpaqueId
    project_id: OpaqueId
    run_id: OpaqueId | None = None
    instance_id: OpaqueId | None = None
    session_id: OpaqueId | None = None
    attempt_id: OpaqueId | None = None
    plan_version: int | None = Field(default=None, ge=1, strict=True)
    assignment_version: int | None = Field(default=None, ge=1, strict=True)
    execution_generation: int | None = Field(default=None, ge=1, strict=True)
    work_package_id: OpaqueId | None = None
    grant_version: int | None = Field(default=None, ge=1, strict=True)

    @model_validator(mode="after")
    def agent_bindings(self) -> Self:
        if self.actor_kind == "agent":
            if self.instance_id is None or self.attempt_id is None:
                raise ValueError("agent actor requires instanceId and attemptId")
        if self.actor_kind == "worker" and self.run_id is None:
            raise ValueError("worker actor requires runId for audited operations")
        return self


class EffectiveReadScope(ContractModel):
    actor: RetrievalActor
    scopes: list[ReadScopeSpec] = Field(min_length=1, max_length=256)
    allowed_source_snapshot_ids: list[OpaqueId] = Field(default_factory=list, max_length=64)
    secret_policy_version: ShortText = "secret-policy-v1"
    scope_hash: Sha256Hex

    @field_validator("scopes")
    @classmethod
    def unique_scopes(cls, value: list[ReadScopeSpec]) -> list[ReadScopeSpec]:
        keys = [(s.kind, s.path) for s in value]
        if len(set(keys)) != len(keys):
            raise ValueError("EffectiveReadScope scopes must be unique")
        return value


class RetrievalSearchRequest(ApiInputModel):
    source_snapshot_id: OpaqueId
    mode: SearchMode = "literal"
    query: ShortText
    path_filter: list[RelativePath] = Field(default_factory=list, max_length=32)
    limit: int = Field(default=10, ge=1, le=50, strict=True)
    max_response_bytes: int = Field(default=32768, ge=512, le=65536, strict=True)

    @field_validator("query")
    @classmethod
    def no_control(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("query must not contain NUL")
        return value


class SearchHit(ContractModel):
    slice_ref: OpaqueId
    file_id: OpaqueId
    relative_path: RelativePath
    content_hash: Sha256Hex
    range: SliceRange
    preview: ShortText | None = None
    preview_hash: Sha256Hex | None = None
    score_explanation: ShortText | None = None


class SearchResult(ContractModel):
    source_snapshot_id: OpaqueId
    generation_id: OpaqueId | None = None
    query_profile_version: ShortText
    mode: SearchMode
    hits: list[SearchHit] = Field(default_factory=list, max_length=50)
    coverage: CoverageSummary
    authorized_hit_count: int = Field(ge=0, strict=True)


class RetrievedSlice(ContractModel):
    slice_ref: OpaqueId
    source_snapshot_id: OpaqueId
    source_binding_hash: Sha256Hex
    file_id: OpaqueId
    content_hash: Sha256Hex
    range: SliceRange
    text_hash: Sha256Hex
    extractor_version: ShortText
    coverage: CoverageSummary
    text: str | None = Field(default=None, max_length=65_536)


class ContextPackMember(ContractModel):
    slice_ref: OpaqueId
    content_hash: Sha256Hex
    reason: ShortText
    bytes_budget: int = Field(ge=0, le=65536, strict=True)


class ContextPack(ContractModel):
    pack_id: OpaqueId
    run_id: OpaqueId
    recipient_actor: RetrievalActor
    source_versions_hash: Sha256Hex
    policy_hash: Sha256Hex
    pack_hash: Sha256Hex
    members: list[ContextPackMember] = Field(default_factory=list, max_length=64)
    missing_reads: list[ShortText] = Field(default_factory=list, max_length=32)
    status: Literal["ready", "partial", "needs_input", "blocked", "expired", "invalidated"] = (
        "ready"
    )
    created_at: UtcDateTime
    expires_at: UtcDateTime | None = None

    @model_validator(mode="after")
    def members_unique(self) -> Self:
        refs = [m.slice_ref for m in self.members]
        if len(set(refs)) != len(refs):
            raise ValueError("ContextPack members sliceRef values must be unique")
        return self


class SummaryCard(ContractModel):
    summary_id: OpaqueId
    pack_id: OpaqueId
    strategy: SummaryStrategy
    strategy_version: ShortText
    summary_hash: Sha256Hex
    source_digest: Sha256Hex
    known: list[ShortText] = Field(default_factory=list, max_length=32)
    uncertain: list[ShortText] = Field(default_factory=list, max_length=32)
    still_needed: list[ShortText] = Field(default_factory=list, max_length=32)
    model_call_id: OpaqueId | None = None
    coverage: CoverageSummary
    status: Literal["ready", "failed", "invalidated"] = "ready"


class CaptureSourceRequest(ApiInputModel):
    project_id: OpaqueId
    source_kind: SourceSnapshotKind
    baseline_id: OpaqueId | None = None
    candidate_id: OpaqueId | None = None
    integration_version_id: OpaqueId | None = None
    document_bundle_id: OpaqueId | None = None
    upload_id: OpaqueId | None = None
    approved_scopes: list[ApprovedScope] = Field(default_factory=list, max_length=64)
