"""D13: document validation fingerprints and document operations.

Revision ID: 20261113_0019
Revises: 20261112_0018
Create Date: 2026-11-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261113_0019"
down_revision: str | None = "20261112_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            ALTER TABLE app.artifact_validation_reports
              ADD COLUMN IF NOT EXISTS config_hash text NULL,
              ADD COLUMN IF NOT EXISTS bundle_hash text NULL,
              ADD COLUMN IF NOT EXISTS input_source_versions_hash text NULL,
              ADD COLUMN IF NOT EXISTS implementation_fingerprint text NULL,
              ADD COLUMN IF NOT EXISTS validation_operation_id text NULL,
              ADD COLUMN IF NOT EXISTS finding_set_hash text NULL,
              ADD COLUMN IF NOT EXISTS coverage_hash text NULL,
              ADD COLUMN IF NOT EXISTS report_fingerprint text NULL
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.document_bundles (
                id text PRIMARY KEY,
                project_id text NOT NULL,
                run_id text NOT NULL,
                entry_candidate_id text NOT NULL,
                entry_content_hash text NOT NULL,
                contract_hash text NOT NULL,
                bundle_hash text NOT NULL,
                source_versions_hash text NOT NULL,
                manifest_object_ref text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT document_bundles_bundle_hash_unique UNIQUE (bundle_hash)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_document_bundles_project_run "
            "ON app.document_bundles (project_id, run_id)"
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.document_operations (
                id text PRIMARY KEY,
                run_id text NOT NULL,
                candidate_id text NOT NULL,
                bundle_id text NULL,
                kind text NOT NULL,
                request_key text NOT NULL,
                request_hash text NOT NULL,
                validator_id text NULL,
                validator_version text NULL,
                config_hash text NULL,
                status text NOT NULL,
                claim_token text NULL,
                dispatch_started_at timestamptz NULL,
                result_ref text NULL,
                error_code text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT document_operations_request_key_unique UNIQUE (request_key)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_document_operations_candidate "
            "ON app.document_operations (candidate_id, status)"
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.document_render_reports (
                id text PRIMARY KEY,
                operation_id text NOT NULL,
                source_hash text NOT NULL,
                bundle_hash text NULL,
                render_profile_hash text NOT NULL,
                pdf_ref text NULL,
                page_set_hash text NULL,
                output_manifest_ref text NULL,
                status text NOT NULL,
                message text NOT NULL DEFAULT '',
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT document_render_reports_operation_unique UNIQUE (operation_id)
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS app.document_render_reports"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.document_operations"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.document_bundles"))
    op.execute(
        sa.text(
            """
            ALTER TABLE app.artifact_validation_reports
              DROP COLUMN IF EXISTS report_fingerprint,
              DROP COLUMN IF EXISTS coverage_hash,
              DROP COLUMN IF EXISTS finding_set_hash,
              DROP COLUMN IF EXISTS validation_operation_id,
              DROP COLUMN IF EXISTS implementation_fingerprint,
              DROP COLUMN IF EXISTS input_source_versions_hash,
              DROP COLUMN IF EXISTS bundle_hash,
              DROP COLUMN IF EXISTS config_hash
            """
        )
    )
