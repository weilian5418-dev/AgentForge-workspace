"""Template catalog orchestration — import only creates versions/audit, never runs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from agentforge.contracts.templates import (
    TemplateDocumentV3,
    TemplateImportRequestV3,
    TemplateImportResponseV3,
)
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.storage.hashing import request_content_hash
from agentforge.templates.contracts import (
    TemplateYamlError,
    detect_template_version,
)
from agentforge.templates.hashing import TEMPLATE_HASH_ALGO_VERSION, compute_template_content_hash
from agentforge.templates.migration import propose_v1_migration, propose_v2_migration
from agentforge.templates.portability import require_portable_document
from agentforge.templates.repository import TemplateRepository, TemplateRepositoryError
from agentforge.templates.yaml_codec import load_strict_document


class TemplateServiceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


class TemplateService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.repo = TemplateRepository(session)

    def import_template(
        self,
        principal: AuthenticatedPrincipal,
        request: TemplateImportRequestV3,
        *,
        idempotency_key: str | None = None,
        request_id: str | None = None,
    ) -> TemplateImportResponseV3:
        if not principal.credential_id or not principal.actor_ref:
            raise TemplateServiceError("unauthorized", "principal required")
        raw = request.yaml_text.encode("utf-8")
        try:
            mapping = load_strict_document(raw)
        except TemplateYamlError as exc:
            raise TemplateServiceError(exc.code, exc.message) from exc

        version = detect_template_version(mapping)
        if version in ("1", "2"):
            raise TemplateServiceError(
                "template_migration_required",
                f"schemaVersion {version} requires migration-preview before import",
            )
        if version != "3":
            raise TemplateServiceError("template_schema_unsupported", "Unsupported schemaVersion")
        if mapping.get("kind") == "template_migration_proposal_v1":
            raise TemplateServiceError(
                "template_migration_required",
                "Migration proposals are not executable v3 templates",
            )
        try:
            document = TemplateDocumentV3.model_validate(mapping)
            require_portable_document(document)
        except TemplateYamlError as exc:
            raise TemplateServiceError(exc.code, exc.message) from exc
        except Exception as exc:
            raise TemplateServiceError(
                "template_schema_invalid", "Invalid v3 template document"
            ) from exc

        content_hash = compute_template_content_hash(document)
        body = {
            "yamlSha256": content_hash,
            "existingTemplateId": request.existing_template_id,
            "expectedCatalogRevision": request.expected_catalog_revision,
            "displaySourceName": request.display_source_name,
        }
        identity_scope = f"template:{principal.actor_ref}"
        operation = "templates.import"
        if idempotency_key:
            request_hash = request_content_hash(
                operation_type=operation,
                target_refs={"scope": identity_scope},
                body=body,
            )
            try:
                prior = self.repo.find_idempotent_result(
                    identity_scope=identity_scope,
                    operation_type=operation,
                    request_key=idempotency_key,
                    request_hash=request_hash,
                )
            except TemplateRepositoryError as exc:
                raise TemplateServiceError(exc.code, exc.message) from exc
            if prior is not None and prior.response_json:
                return TemplateImportResponseV3.model_validate(prior.response_json)

        now = _now()
        if request.existing_template_id:
            template = self.repo.get_template(request.existing_template_id, for_update=True)
            if template is None:
                raise TemplateServiceError("template_not_found", "Template not found")
            if template.owner_principal != principal.actor_ref:
                raise TemplateServiceError("forbidden", "Not allowed to write this template")
            if template.status != "active":
                raise TemplateServiceError(
                    "template_archived", "Archived templates cannot gain versions"
                )
            if (
                request.expected_catalog_revision is not None
                and template.catalog_revision != request.expected_catalog_revision
            ):
                raise TemplateServiceError(
                    "catalog_revision_conflict",
                    "Template catalog revision mismatch",
                )
        else:
            template = self.repo.insert_template(
                name=document.name,
                owner_principal=principal.actor_ref,
                created_by=principal.actor_ref,
                now=now,
            )

        version_row = self.repo.insert_version(
            template=template,
            document=document,
            source_kind="import",
            created_by=principal.actor_ref,
            now=now,
        )
        self.repo.append_catalog_audit(
            action="import",
            actor=principal.actor_ref,
            request_id=request_id,
            template_id=template.id,
            template_version_id=version_row.id,
            run_id=None,
            content_hash=version_row.content_hash,
            summary={
                "byteLength": len(raw),
                "versionNo": version_row.version_no,
                "displaySourceName": request.display_source_name,
            },
            now=now,
        )
        response = TemplateImportResponseV3(
            template_id=template.id,
            template_version_id=version_row.id,
            version_no=version_row.version_no,
            schema_version="3",
            content_hash=version_row.content_hash,
            hash_algo_version=TEMPLATE_HASH_ALGO_VERSION,
            catalog_revision=template.catalog_revision,
        )
        if idempotency_key:
            self.repo.store_idempotent_result(
                identity_scope=identity_scope,
                operation_type=operation,
                request_key=idempotency_key,
                body=body,
                response=response.model_dump(mode="json", by_alias=True),
                status_code=201,
            )
        self.session.flush()
        return response

    def migration_preview(self, yaml_text: str) -> dict[str, Any]:
        try:
            mapping = load_strict_document(yaml_text.encode("utf-8"))
        except TemplateYamlError as exc:
            raise TemplateServiceError(exc.code, exc.message) from exc
        version = detect_template_version(mapping)
        if version == "1":
            proposal = propose_v1_migration(mapping)
        elif version == "2":
            proposal = propose_v2_migration(mapping)
        elif version == "3":
            raise TemplateServiceError(
                "migration_not_required",
                "schemaVersion 3 does not use migration-preview",
            )
        else:
            raise TemplateServiceError("template_schema_unsupported", "Unsupported schemaVersion")
        return proposal.model_dump(mode="json", by_alias=True)
