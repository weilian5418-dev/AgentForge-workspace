"""Typed short-transaction access for collaboration templates."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.templates import TemplateDocumentV3
from agentforge.storage.hashing import request_content_hash
from agentforge.storage.models import (
    CollaborationTemplateRow,
    CollaborationTemplateVersionRow,
    IdempotencyRequest,
    TemplateApplicationRow,
    TemplateAuditEventRow,
    TemplatePreviewRow,
)
from agentforge.templates.hashing import (
    TEMPLATE_HASH_ALGO_VERSION,
    compute_template_content_hash,
)


class TemplateRepositoryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class TemplateRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_template(
        self, template_id: str, *, for_update: bool = False
    ) -> CollaborationTemplateRow | None:
        if for_update:
            return self.session.get(
                CollaborationTemplateRow, template_id, with_for_update=True, populate_existing=True
            )
        return self.session.get(CollaborationTemplateRow, template_id)

    def get_version(
        self, version_id: str, *, for_update: bool = False
    ) -> CollaborationTemplateVersionRow | None:
        if for_update:
            row = self.session.get(
                CollaborationTemplateVersionRow,
                version_id,
                with_for_update=True,
                populate_existing=True,
            )
        else:
            row = self.session.get(CollaborationTemplateVersionRow, version_id)
        if row is None:
            return None
        self._verify_version_hash(row)
        return row

    def _verify_version_hash(self, row: CollaborationTemplateVersionRow) -> None:
        document = TemplateDocumentV3.model_validate(row.document_json)
        actual = compute_template_content_hash(document)
        if actual != row.content_hash:
            raise TemplateRepositoryError(
                "template_hash_mismatch",
                "Stored template version content hash does not match document",
            )

    def latest_version_no(self, template_id: str) -> int:
        rows = self.session.scalars(
            select(CollaborationTemplateVersionRow.version_no).where(
                CollaborationTemplateVersionRow.template_id == template_id
            )
        ).all()
        return max(rows) if rows else 0

    def insert_template(
        self,
        *,
        name: str,
        owner_principal: str,
        created_by: str,
        now: datetime,
    ) -> CollaborationTemplateRow:
        row = CollaborationTemplateRow(
            id=_id("tmpl"),
            name=name,
            owner_principal=owner_principal,
            status="active",
            catalog_revision=1,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        self.session.add(row)
        return row

    def insert_version(
        self,
        *,
        template: CollaborationTemplateRow,
        document: TemplateDocumentV3,
        source_kind: str,
        created_by: str,
        now: datetime,
    ) -> CollaborationTemplateVersionRow:
        content_hash = compute_template_content_hash(document)
        existing = self.session.scalar(
            select(CollaborationTemplateVersionRow).where(
                CollaborationTemplateVersionRow.template_id == template.id,
                CollaborationTemplateVersionRow.content_hash == content_hash,
            )
        )
        if existing is not None:
            return existing
        version_no = self.latest_version_no(template.id) + 1
        row = CollaborationTemplateVersionRow(
            id=_id("tmplv"),
            template_id=template.id,
            version_no=version_no,
            schema_version="3",
            document_json=document.model_dump(mode="json", by_alias=True, exclude_none=True),
            content_hash=content_hash,
            hash_algo_version=TEMPLATE_HASH_ALGO_VERSION,
            source_kind=source_kind,
            created_by=created_by,
            created_at=now,
        )
        self.session.add(row)
        template.catalog_revision += 1
        template.updated_at = now
        return row

    def save_preview(self, row: TemplatePreviewRow) -> TemplatePreviewRow:
        self.session.add(row)
        return row

    def get_preview(
        self, preview_id: str, *, for_update: bool = False
    ) -> TemplatePreviewRow | None:
        if for_update:
            return self.session.get(
                TemplatePreviewRow, preview_id, with_for_update=True, populate_existing=True
            )
        return self.session.get(TemplatePreviewRow, preview_id)

    def insert_application(self, row: TemplateApplicationRow) -> TemplateApplicationRow:
        self.session.add(row)
        return row

    def append_catalog_audit(
        self,
        *,
        action: str,
        actor: str,
        request_id: str | None,
        template_id: str | None,
        template_version_id: str | None,
        run_id: str | None,
        content_hash: str | None,
        summary: dict[str, Any],
        now: datetime,
    ) -> TemplateAuditEventRow:
        row = TemplateAuditEventRow(
            id=_id("tmpla"),
            action=action,
            actor=actor,
            request_id=request_id,
            template_id=template_id,
            template_version_id=template_version_id,
            run_id=run_id,
            content_hash=content_hash,
            summary_json=summary,
            created_at=now,
        )
        self.session.add(row)
        return row

    def find_idempotent_result(
        self,
        *,
        identity_scope: str,
        operation_type: str,
        request_key: str,
        request_hash: str,
    ) -> IdempotencyRequest | None:
        row = self.session.scalar(
            select(IdempotencyRequest).where(
                IdempotencyRequest.identity_scope == identity_scope,
                IdempotencyRequest.operation_type == operation_type,
                IdempotencyRequest.request_key == request_key,
            )
        )
        if row is None:
            return None
        if row.request_hash != request_hash:
            raise TemplateRepositoryError(
                "idempotency_conflict",
                "Idempotency-Key reused with a different request body",
            )
        return row

    def store_idempotent_result(
        self,
        *,
        identity_scope: str,
        operation_type: str,
        request_key: str,
        body: dict[str, Any],
        response: dict[str, Any],
        status_code: int = 201,
    ) -> IdempotencyRequest:
        request_hash = request_content_hash(
            operation_type=operation_type,
            target_refs={"scope": identity_scope},
            body=body,
        )
        row = IdempotencyRequest(
            id=_id("idem"),
            identity_scope=identity_scope,
            operation_type=operation_type,
            request_key=request_key,
            request_hash=request_hash,
            state="completed",
            response_status_code=status_code,
            response_json=response,
        )
        self.session.add(row)
        return row
