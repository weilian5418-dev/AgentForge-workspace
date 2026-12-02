"""Bounded project knowledge documents backed by project inputs."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText, UtcDateTime


class KnowledgeDocumentSummary(ContractModel):
    id: OpaqueId
    project_id: OpaqueId
    name: ShortText
    content_type: ShortText | None = None
    size_bytes: int = Field(ge=0, strict=True)
    sha256: Sha256Hex
    status: ShortText
    updated_at: UtcDateTime
    doc_type: Literal["Markdown", "OpenAPI", "Text", "Other"] = "Markdown"
    scope: ShortText = "当前项目"
    ready: bool = True


class KnowledgeDocumentListResponse(ContractModel):
    items: list[KnowledgeDocumentSummary] = Field(default_factory=list, max_length=200)


class KnowledgeDocumentContentResponse(ContractModel):
    id: OpaqueId
    project_id: OpaqueId
    name: ShortText
    content_type: ShortText | None = None
    markdown: str = Field(max_length=2_000_000)
    updated_at: UtcDateTime
    doc_type: Literal["Markdown", "OpenAPI", "Text", "Other"] = "Markdown"
    scope: ShortText = "当前项目"


class KnowledgeDocumentCreateRequest(ApiInputModel):
    name: ShortText
    content: str = Field(min_length=1, max_length=2_000_000)
    content_type: ShortText | None = "text/markdown"


class KnowledgeDocumentUpdateRequest(ApiInputModel):
    content: str = Field(min_length=1, max_length=2_000_000)
    content_type: ShortText | None = None
