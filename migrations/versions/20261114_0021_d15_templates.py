"""D15: collaboration template catalog, previews, applications, audit.

Revision ID: 20261114_0021
Revises: 20261113_0020
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261114_0021"
down_revision: str | None = "20261113_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            ALTER TABLE app.plan_proposals
              DROP CONSTRAINT IF EXISTS plan_proposals_source_check
            """
        )
    )
    op.execute(
        sa.text(
            """
            ALTER TABLE app.plan_proposals
              ADD CONSTRAINT plan_proposals_source_check
              CHECK (source = ANY (ARRAY[
                'rules'::text, 'model'::text, 'auto'::text, 'template'::text
              ]))
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.collaboration_templates (
                id text PRIMARY KEY,
                name text NOT NULL,
                owner_principal text NOT NULL,
                status text NOT NULL DEFAULT 'active',
                catalog_revision integer NOT NULL DEFAULT 1,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT collaboration_templates_status_check
                  CHECK (status = ANY (ARRAY['active'::text, 'archived'::text])),
                CONSTRAINT collaboration_templates_revision_check
                  CHECK (catalog_revision >= 1)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_collaboration_templates_owner "
            "ON app.collaboration_templates (owner_principal, updated_at DESC)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.collaboration_template_versions (
                id text PRIMARY KEY,
                template_id text NOT NULL
                  REFERENCES app.collaboration_templates(id) ON DELETE CASCADE,
                version_no integer NOT NULL,
                schema_version text NOT NULL,
                document_json jsonb NOT NULL,
                content_hash text NOT NULL,
                hash_algo_version text NOT NULL,
                source_kind text NOT NULL,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT collaboration_template_versions_schema_check
                  CHECK (schema_version = '3'),
                CONSTRAINT collaboration_template_versions_no_check
                  CHECK (version_no >= 1),
                CONSTRAINT collaboration_template_versions_source_check
                  CHECK (source_kind = ANY (ARRAY[
                    'import'::text, 'export'::text, 'authored'::text
                  ])),
                CONSTRAINT collaboration_template_versions_unique_no
                  UNIQUE (template_id, version_no),
                CONSTRAINT collaboration_template_versions_unique_hash
                  UNIQUE (template_id, content_hash)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.template_previews (
                id text PRIMARY KEY,
                preview_kind text NOT NULL,
                principal text NOT NULL,
                run_id text NULL REFERENCES app.runs(id) ON DELETE CASCADE,
                template_version_id text NULL
                  REFERENCES app.collaboration_template_versions(id),
                source_run_id text NULL REFERENCES app.runs(id) ON DELETE CASCADE,
                source_plan_version integer NULL,
                parameters_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                bindings_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                payload_json jsonb NOT NULL,
                preview_hash text NOT NULL,
                export_hash text NULL,
                lifecycle text NOT NULL DEFAULT 'active',
                expires_at timestamptz NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                applied_at timestamptz NULL,
                CONSTRAINT template_previews_kind_check
                  CHECK (preview_kind = ANY (ARRAY[
                    'instantiate'::text, 'export'::text
                  ])),
                CONSTRAINT template_previews_lifecycle_check
                  CHECK (lifecycle = ANY (ARRAY[
                    'active'::text, 'applied'::text, 'expired'::text,
                    'superseded'::text, 'invalidated'::text
                  ])),
                CONSTRAINT template_previews_instantiate_shape_check
                  CHECK (
                    (preview_kind = 'instantiate'
                      AND run_id IS NOT NULL
                      AND template_version_id IS NOT NULL
                      AND source_run_id IS NULL
                      AND source_plan_version IS NULL
                      AND export_hash IS NULL)
                    OR
                    (preview_kind = 'export'
                      AND source_run_id IS NOT NULL
                      AND source_plan_version IS NOT NULL
                      AND source_plan_version >= 1
                      AND export_hash IS NOT NULL
                      AND run_id IS NULL
                      AND template_version_id IS NULL)
                  )
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_template_previews_run "
            "ON app.template_previews (run_id, created_at DESC)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.template_applications (
                id text PRIMARY KEY,
                preview_id text NOT NULL UNIQUE
                  REFERENCES app.template_previews(id),
                run_id text NOT NULL REFERENCES app.runs(id) ON DELETE CASCADE,
                plan_version integer NOT NULL,
                template_version_id text NOT NULL
                  REFERENCES app.collaboration_template_versions(id),
                template_content_hash text NOT NULL,
                preview_hash text NOT NULL,
                parameters_hash text NOT NULL,
                binding_hash text NOT NULL,
                applied_by text NOT NULL,
                idempotency_key text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT template_applications_plan_version_check
                  CHECK (plan_version >= 1),
                CONSTRAINT template_applications_run_plan_unique
                  UNIQUE (run_id, plan_version),
                CONSTRAINT template_applications_plan_fk
                  FOREIGN KEY (run_id, plan_version)
                  REFERENCES app.plans(run_id, version)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.template_audit_events (
                id text PRIMARY KEY,
                action text NOT NULL,
                actor text NOT NULL,
                request_id text NULL,
                template_id text NULL
                  REFERENCES app.collaboration_templates(id) ON DELETE SET NULL,
                template_version_id text NULL
                  REFERENCES app.collaboration_template_versions(id)
                  ON DELETE SET NULL,
                run_id text NULL REFERENCES app.runs(id) ON DELETE SET NULL,
                content_hash text NULL,
                summary_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT template_audit_events_action_check
                  CHECK (action = ANY (ARRAY[
                    'import'::text, 'export'::text, 'origin_review'::text,
                    'archive'::text, 'preview'::text, 'apply'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_template_audit_events_template "
            "ON app.template_audit_events (template_id, created_at DESC)"
        )
    )


def downgrade() -> None:
    raise NotImplementedError("D15 template migration does not support downgrade")
