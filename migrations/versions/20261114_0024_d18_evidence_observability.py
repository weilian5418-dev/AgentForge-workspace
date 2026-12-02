"""D18 A: evidence bundles, audit, diagnostic grants, draft goal sets.

Revision ID: 20261114_0024
Revises: 20261114_0023
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261114_0024"
down_revision: str | None = "20261114_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.evidence_bundles (
                id text PRIMARY KEY,
                export_id text NOT NULL,
                run_id text NOT NULL REFERENCES app.runs(id) ON DELETE CASCADE,
                project_id text NOT NULL,
                manifest_hash text NOT NULL,
                payload_ref text NOT NULL,
                projection_version text NOT NULL,
                redaction_policy_version text NOT NULL,
                body_permission text NOT NULL,
                complete boolean NOT NULL DEFAULT false,
                gaps_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                watermarks_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                status text NOT NULL DEFAULT 'ready',
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT evidence_bundles_export_unique UNIQUE (export_id),
                CONSTRAINT evidence_bundles_body_permission_check
                  CHECK (body_permission = ANY (ARRAY[
                    'metadata_only'::text, 'authorized_bodies'::text, 'denied'::text
                  ])),
                CONSTRAINT evidence_bundles_status_check
                  CHECK (status = ANY (ARRAY[
                    'pending'::text, 'ready'::text, 'failed'::text, 'revoked'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS evidence_bundles_run_idx "
            "ON app.evidence_bundles (run_id, created_at)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.evidence_projection_offsets (
                id text PRIMARY KEY,
                source text NOT NULL,
                run_id text NULL,
                last_sequence bigint NOT NULL DEFAULT 0,
                schema_version text NOT NULL DEFAULT '1',
                projection_version text NOT NULL,
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT evidence_projection_offsets_source_run_uq
                  UNIQUE (source, run_id)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.diagnostic_capture_grants (
                id text PRIMARY KEY,
                scope_json jsonb NOT NULL,
                categories_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                max_captures integer NOT NULL DEFAULT 1,
                max_bytes integer NOT NULL DEFAULT 65536,
                redaction_policy_version text NOT NULL,
                approved_by text NOT NULL,
                expires_at timestamptz NOT NULL,
                revoked_at timestamptz NULL,
                capture_count integer NOT NULL DEFAULT 0,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT diagnostic_capture_grants_max_captures_check
                  CHECK (max_captures >= 0),
                CONSTRAINT diagnostic_capture_grants_max_bytes_check
                  CHECK (max_bytes >= 0)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.admin_audit_events (
                audit_id text PRIMARY KEY,
                actor_ref text NOT NULL,
                event_type text NOT NULL,
                payload jsonb NOT NULL,
                action_digest text NULL,
                request_id text NULL,
                created_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS admin_audit_events_created_idx "
            "ON app.admin_audit_events (created_at)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.metric_goal_sets (
                goal_set_version text PRIMARY KEY,
                approval_status text NOT NULL DEFAULT 'draft',
                reference_only boolean NOT NULL DEFAULT true,
                payload_json jsonb NOT NULL,
                confirmed_by text NULL,
                confirmed_at timestamptz NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT metric_goal_sets_approval_check
                  CHECK (approval_status = ANY (ARRAY[
                    'draft'::text, 'confirmed'::text, 'superseded'::text, 'rejected'::text
                  ]))
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS app.metric_goal_sets"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.admin_audit_events"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.diagnostic_capture_grants"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.evidence_projection_offsets"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.evidence_bundles"))
