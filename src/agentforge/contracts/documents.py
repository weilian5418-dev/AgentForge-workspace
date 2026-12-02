"""Document / Markdown / PPTX artifact contracts (D13)."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, field_validator, model_validator

from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import (
    CheckStatus,
    OpaqueId,
    RelativePath,
    Sha256Hex,
    ShortText,
    normalize_relative_path,
)


def normalize_approved_scope(value: str) -> str:
    """Relative scope; trailing '/' marks a directory prefix grant."""
    directory = value.endswith("/") or value.endswith("\\")
    base = normalize_relative_path(value.rstrip("/\\"))
    return base + "/" if directory else base


ApprovedScope = Annotated[str, AfterValidator(normalize_approved_scope)]

DOCUMENTS_SCHEMA_VERSION: Literal["1"] = "1"

MarkdownDialect = Literal["commonmark-af-v1"]
ExternalLinkPolicy = Literal["offline", "authorized_probe"]
FindingSeverity = Literal["error", "warning", "review_required"]
DocumentOperationKind = Literal[
    "validate",
    "render",
    "preview",
    "import",
    "generate",
]
DocumentOperationStatus = Literal[
    "accepted",
    "prepared",
    "dispatching",
    "succeeded",
    "failed",
    "unknown",
    "needs_reconciliation",
    "canceled",
]
SourceKind = Literal[
    "workspace_file",
    "baseline_file",
    "candidate",
    "integration_member",
    "web_snapshot",
    "upload",
]
LocationKind = Literal["markdown", "pptx"]

# First-batch trusted validator identities: id@version (canonical).
MARKDOWN_STRUCTURE = ("markdown_structure", "1")
MARKDOWN_RESOURCES = ("markdown_resources", "1")
MARKDOWN_SOURCES = ("markdown_sources", "1")
PPTX_PACKAGE = ("pptx_package", "1")
PPTX_CONTENT = ("pptx_content", "1")
PPTX_RENDER = ("pptx_render", "1")
PPTX_LAYOUT = ("pptx_layout", "1")

DOCUMENT_VALIDATOR_KEYS: frozenset[tuple[str, str]] = frozenset(
    {
        MARKDOWN_STRUCTURE,
        MARKDOWN_RESOURCES,
        MARKDOWN_SOURCES,
        PPTX_PACKAGE,
        PPTX_CONTENT,
        PPTX_RENDER,
        PPTX_LAYOUT,
    }
)

# ID-only registry lookup is allowed only for these baseline D06 profiles.
BASELINE_COMPAT_VALIDATOR_IDS: frozenset[str] = frozenset({"sha256_presence", "utf8_text"})


def validator_key(validator_id: str, version: str) -> str:
    return f"{validator_id}@{version}"


class SectionRequirement(ContractModel):
    criterion_id: OpaqueId
    heading: ShortText
    aliases: list[ShortText] = Field(default_factory=list, max_length=8)
    minimum_characters: int = Field(default=0, ge=0, le=100_000, strict=True)

    @field_validator("aliases")
    @classmethod
    def unique_aliases(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Section aliases must be unique")
        return value


class MarkdownRequirements(ContractModel):
    dialect: MarkdownDialect = "commonmark-af-v1"
    required_sections: list[SectionRequirement] = Field(default_factory=list, max_length=64)
    allow_raw_html: bool = Field(default=False, strict=True)
    require_source_mapping: bool = Field(default=True, strict=True)
    external_link_policy: ExternalLinkPolicy = "offline"
    minimum_section_characters: int = Field(default=0, ge=0, le=100_000, strict=True)

    @model_validator(mode="after")
    def unique_section_criteria(self) -> Self:
        ids = [section.criterion_id for section in self.required_sections]
        if len(set(ids)) != len(ids):
            raise ValueError("requiredSections criterionId values must be unique")
        headings = [section.heading.casefold() for section in self.required_sections]
        if len(set(headings)) != len(headings):
            raise ValueError("requiredSections heading values must be unique (case-insensitive)")
        return self


class PptxRequirements(ContractModel):
    min_slides: int = Field(ge=1, le=200, strict=True)
    max_slides: int = Field(ge=1, le=200, strict=True)
    require_titles: bool = Field(default=True, strict=True)
    require_notes: bool = Field(default=True, strict=True)
    permitted_features_profile: ShortText
    require_all_page_render: bool = Field(default=True, strict=True)
    require_visual_review: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def slide_bounds(self) -> Self:
        if self.min_slides > self.max_slides:
            raise ValueError("minSlides must be <= maxSlides")
        return self


class SourceRange(ContractModel):
    start_line: int | None = Field(default=None, ge=1, strict=True)
    end_line: int | None = Field(default=None, ge=1, strict=True)
    start_page: int | None = Field(default=None, ge=1, strict=True)
    end_page: int | None = Field(default=None, ge=1, strict=True)
    symbol: ShortText | None = None

    @model_validator(mode="after")
    def ordered_ranges(self) -> Self:
        if (
            self.start_line is not None
            and self.end_line is not None
            and self.end_line < self.start_line
        ):
            raise ValueError("endLine must be >= startLine")
        if (
            self.start_page is not None
            and self.end_page is not None
            and self.end_page < self.start_page
        ):
            raise ValueError("endPage must be >= startPage")
        return self


class SourceRef(ContractModel):
    source_id: OpaqueId
    kind: SourceKind
    project_id: OpaqueId
    content_hash: Sha256Hex
    extractor_version: ShortText
    read_authorization_ref: OpaqueId
    workspace_id: OpaqueId | None = None
    baseline_id: OpaqueId | None = None
    candidate_id: OpaqueId | None = None
    integration_version_id: OpaqueId | None = None
    relative_path: RelativePath | None = None
    range: SourceRange | None = None
    snapshot_object_hash: Sha256Hex | None = None

    @model_validator(mode="after")
    def web_requires_snapshot(self) -> Self:
        if self.kind == "web_snapshot" and self.snapshot_object_hash is None:
            raise ValueError("web_snapshot SourceRef requires snapshotObjectHash")
        return self


class ResourceRef(ContractModel):
    bundle_path: RelativePath
    content_hash: Sha256Hex
    media_type: ShortText
    size_bytes: int = Field(ge=0, le=64 * 1024 * 1024, strict=True)
    origin_ref: OpaqueId | None = None
    max_pixels: int | None = Field(default=None, ge=1, le=100_000_000, strict=True)


class BundleFileEntry(ContractModel):
    relative_path: RelativePath
    content_hash: Sha256Hex
    size: int = Field(ge=0, le=64 * 1024 * 1024, strict=True)
    media_type: ShortText
    origin_ref: OpaqueId | None = None


class DocumentBundle(ContractModel):
    schema_version: Literal["1"] = DOCUMENTS_SCHEMA_VERSION
    project_id: OpaqueId
    run_id: OpaqueId
    entry_candidate_id: OpaqueId
    entry_content_hash: Sha256Hex
    entry_relative_path: RelativePath
    contract_hash: Sha256Hex
    approved_scopes: list[ApprovedScope] = Field(min_length=1, max_length=64)
    files: list[BundleFileEntry] = Field(min_length=1, max_length=5000)
    source_refs: list[SourceRef] = Field(default_factory=list, max_length=512)
    bundle_hash: Sha256Hex
    source_versions_hash: Sha256Hex

    @model_validator(mode="after")
    def consistent_bundle(self) -> Self:
        paths = [entry.relative_path for entry in self.files]
        if len(set(paths)) != len(paths):
            raise ValueError("Bundle file relativePath values must be unique")
        folded = {path.casefold() for path in paths}
        if len(folded) != len(paths):
            raise ValueError("Bundle file paths must not collide under case folding")
        if self.entry_relative_path not in paths:
            raise ValueError("entryRelativePath must be listed in files")
        entry = next(f for f in self.files if f.relative_path == self.entry_relative_path)
        if entry.content_hash != self.entry_content_hash:
            raise ValueError("entryContentHash must match the entry file contentHash")
        source_ids = [ref.source_id for ref in self.source_refs]
        if len(set(source_ids)) != len(source_ids):
            raise ValueError("sourceRefs sourceId values must be unique")
        return self


class DocumentLocation(ContractModel):
    kind: LocationKind
    relative_path: RelativePath | None = None
    line: int | None = Field(default=None, ge=1, strict=True)
    column: int | None = Field(default=None, ge=1, strict=True)
    section_id: ShortText | None = None
    slide_id: OpaqueId | None = None
    page_index: int | None = Field(default=None, ge=1, strict=True)
    shape_id: OpaqueId | None = None
    relationship_id: OpaqueId | None = None

    @model_validator(mode="after")
    def location_fields(self) -> Self:
        if self.kind == "markdown" and self.relative_path is None and self.section_id is None:
            raise ValueError("markdown location requires relativePath or sectionId")
        if self.kind == "pptx" and self.slide_id is None and self.page_index is None:
            raise ValueError("pptx location requires slideId or pageIndex")
        return self


class DocumentFinding(ContractModel):
    code: ShortText
    severity: FindingSeverity
    criterion_id: OpaqueId
    location: DocumentLocation
    message: ShortText
    evidence_refs: list[OpaqueId] = Field(default_factory=list, max_length=32)
    suggested_repair: ShortText | None = None

    @field_validator("suggested_repair")
    @classmethod
    def no_shell_repair(cls, value: str | None) -> str | None:
        if value is None:
            return value
        lowered = value.casefold()
        banned = ("rm -", "curl ", "wget ", "powershell", "cmd.exe", "/bin/sh", "bash -")
        if any(token in lowered for token in banned):
            raise ValueError("suggestedRepair must not contain executable shell commands")
        return value


class CriterionCoverage(ContractModel):
    criterion_id: OpaqueId
    status: CheckStatus
    finding_codes: list[ShortText] = Field(default_factory=list, max_length=32)


class DocumentCheckOutcome(ContractModel):
    validator_id: OpaqueId
    validator_version: ShortText
    status: CheckStatus
    findings: list[DocumentFinding] = Field(default_factory=list, max_length=512)
    coverage: list[CriterionCoverage] = Field(default_factory=list, max_length=128)
    evidence_refs: list[OpaqueId] = Field(default_factory=list, max_length=128)
    message: ShortText


class RendererProfile(ContractModel):
    profile_id: OpaqueId
    version: ShortText
    image_digest: ShortText
    libreoffice_version: ShortText
    poppler_version: ShortText
    font_manifest_hash: Sha256Hex
    architecture: Literal["x86_64", "aarch64"]
    locale: ShortText
    dpi: int = Field(ge=72, le=600, strict=True)
    export_options_hash: Sha256Hex

    @property
    def profile_hash_payload(self) -> dict[str, object]:
        return {
            "profileId": self.profile_id,
            "version": self.version,
            "imageDigest": self.image_digest,
            "libreofficeVersion": self.libreoffice_version,
            "popplerVersion": self.poppler_version,
            "fontManifestHash": self.font_manifest_hash,
            "architecture": self.architecture,
            "locale": self.locale,
            "dpi": self.dpi,
            "exportOptionsHash": self.export_options_hash,
        }


class DocumentOperationRef(ContractModel):
    operation_id: OpaqueId
    kind: DocumentOperationKind
    status: DocumentOperationStatus
    candidate_id: OpaqueId
    bundle_hash: Sha256Hex
    validator_id: OpaqueId | None = None
    validator_version: ShortText | None = None
    config_hash: Sha256Hex | None = None
    request_hash: Sha256Hex


class MarkdownStructureConfig(ContractModel):
    """Canonical config body for markdown_structure@1."""

    schema_version: Literal["1"] = "1"
    required_sections: list[ShortText] = Field(min_length=1, max_length=64)
    minimum_section_characters: int = Field(default=0, ge=0, le=100_000, strict=True)
    allow_raw_html: bool = Field(default=False, strict=True)

    @field_validator("required_sections")
    @classmethod
    def unique_sections(cls, value: list[str]) -> list[str]:
        if len({item.casefold() for item in value}) != len(value):
            raise ValueError("requiredSections must be unique (case-insensitive)")
        return value


class MarkdownResourcesConfig(ContractModel):
    schema_version: Literal["1"] = "1"
    external_link_policy: ExternalLinkPolicy = "offline"
    allow_data_uri: bool = Field(default=False, strict=True)


class MarkdownSourcesConfig(ContractModel):
    schema_version: Literal["1"] = "1"
    require_source_mapping: bool = Field(default=True, strict=True)


class PptxPackageConfig(ContractModel):
    schema_version: Literal["1"] = "1"
    permitted_features_profile: ShortText = "pptx-safe-v1"


class PptxContentConfig(ContractModel):
    schema_version: Literal["1"] = "1"
    min_slides: int = Field(default=1, ge=1, le=200, strict=True)
    max_slides: int = Field(default=50, ge=1, le=200, strict=True)
    require_titles: bool = Field(default=True, strict=True)
    require_notes: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def slide_bounds(self) -> Self:
        if self.min_slides > self.max_slides:
            raise ValueError("minSlides must be <= maxSlides")
        return self


class PptxRenderConfig(ContractModel):
    schema_version: Literal["1"] = "1"
    renderer_profile_id: OpaqueId
    require_all_pages: bool = Field(default=True, strict=True)


class PptxLayoutConfig(ContractModel):
    schema_version: Literal["1"] = "1"
    algorithm_version: ShortText = "layout-heuristics-v1"
    review_required_on_anomaly: bool = Field(default=True, strict=True)
