"""Domain-internal DTOs for template parse / migration / parameter resolution."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import OpaqueId, ShortText
from agentforge.contracts.templates import TemplateDocumentV3, TemplateParameterSpecV3

TemplateSchemaVersion = Literal["1", "2", "3"]
ParseStatus = Literal["ok", "invalid", "unsupported", "migration_required"]
MigrationKind = Literal["template_migration_proposal_v1"]


class TemplateParseIssue(ContractModel):
    code: ShortText
    field_path: ShortText | None = None
    message: ShortText


class TemplateParseResult(ContractModel):
    status: ParseStatus
    schema_version: TemplateSchemaVersion | None = None
    document: TemplateDocumentV3 | None = None
    issues: list[TemplateParseIssue] = Field(default_factory=list, max_length=128)
    raw_mapping: dict[str, Any] | None = None


class MigrationGap(ContractModel):
    field_path: ShortText
    reason_code: ShortText
    message: ShortText
    user_decision_required: bool = Field(strict=True)


class MigrationProposal(ContractModel):
    """Advice only — never accepted by import as an executable v3 document."""

    kind: MigrationKind = "template_migration_proposal_v1"
    source_schema_version: Literal["1", "2"]
    migrator_version: ShortText = "template-migrator-v1"
    proposed_document: dict[str, Any]
    gaps: list[MigrationGap] = Field(default_factory=list, max_length=128)
    notes: list[ShortText] = Field(default_factory=list, max_length=32)


class ResolvedParameterSet(ContractModel):
    values: dict[str, str | int | bool] = Field(default_factory=dict, max_length=64)
    missing_required: list[str] = Field(default_factory=list, max_length=64)
    unused_supplied: list[str] = Field(default_factory=list, max_length=64)


class ParameterResolutionError(Exception):
    def __init__(self, code: str, message: str, *, field_path: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_path = field_path


class TemplateYamlError(Exception):
    def __init__(self, code: str, message: str, *, field_path: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_path = field_path


def detect_template_version(value: Any) -> TemplateSchemaVersion | Literal["unsupported"]:
    if not isinstance(value, dict):
        return "unsupported"
    version = value.get("schemaVersion", value.get("schema_version"))
    if version == "1":
        return "1"
    if version == "2":
        return "2"
    if version == "3":
        return "3"
    return "unsupported"


__all__ = [
    "MigrationGap",
    "MigrationKind",
    "MigrationProposal",
    "ParameterResolutionError",
    "ParseStatus",
    "ResolvedParameterSet",
    "TemplateDocumentV3",
    "TemplateParameterSpecV3",
    "TemplateParseIssue",
    "TemplateParseResult",
    "TemplateSchemaVersion",
    "TemplateYamlError",
    "OpaqueId",
    "detect_template_version",
]
