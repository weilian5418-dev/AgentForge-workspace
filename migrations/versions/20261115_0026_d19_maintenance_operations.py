"""D19 A: installations + maintenance_operations (+ steps).

Revision ID: 20261115_0026
Revises: 20261114_0025
Create Date: 2026-11-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261115_0026"
down_revision: str | None = "20261114_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.installations (
                id text PRIMARY KEY,
                deployment_id text NOT NULL,
                deployment_epoch integer NOT NULL DEFAULT 1,
                state_root text NOT NULL,
                release_id text NULL,
                trust_key_version integer NOT NULL DEFAULT 1,
                source_lineage text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT installations_epoch_check CHECK (deployment_epoch >= 1),
                CONSTRAINT installations_trust_key_check CHECK (trust_key_version >= 1)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.maintenance_operations (
                id text PRIMARY KEY,
                installation_id text NOT NULL,
                deployment_id text NOT NULL,
                plan_hash text NOT NULL,
                kind text NOT NULL,
                status text NOT NULL,
                from_vector_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                to_vector_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                decision_json jsonb NULL,
                current_step text NULL,
                idempotency_key text NULL,
                error_code text NULL,
                error_message text NULL,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT maintenance_operations_kind_check
                  CHECK (kind = ANY (ARRAY[
                    'upgrade'::text, 'backup'::text, 'restore'::text,
                    'migrate'::text, 'resume'::text, 'other'::text
                  ])),
                CONSTRAINT maintenance_operations_status_check
                  CHECK (status = ANY (ARRAY[
                    'prepare'::text, 'gated'::text, 'draining'::text,
                    'backup_verifying'::text, 'migrating'::text, 'validating'::text,
                    'awaiting_resume'::text, 'completed'::text, 'failed'::text, 'unknown'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS maintenance_operations_idempotency_uq
              ON app.maintenance_operations (idempotency_key)
              WHERE idempotency_key IS NOT NULL
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.maintenance_steps (
                id text PRIMARY KEY,
                operation_id text NOT NULL,
                step_key text NOT NULL,
                status text NOT NULL,
                request_hash text NULL,
                receipt_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                started_at timestamptz NULL,
                finished_at timestamptz NULL,
                error_code text NULL,
                error_message text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT maintenance_steps_status_check
                  CHECK (status = ANY (ARRAY[
                    'pending'::text, 'running'::text, 'completed'::text,
                    'failed'::text, 'skipped'::text, 'unknown'::text
                  ])),
                CONSTRAINT maintenance_steps_op_step_uq UNIQUE (operation_id, step_key)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.component_runtime_bindings (
                id text PRIMARY KEY,
                installation_id text NOT NULL,
                component_id text NOT NULL,
                ownership text NOT NULL,
                process_key text NULL,
                pid integer NULL,
                container_id text NULL,
                image_digest text NULL,
                deployment_epoch integer NOT NULL DEFAULT 1,
                config_hash text NULL,
                health text NOT NULL DEFAULT 'unknown',
                capability_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                started_at timestamptz NULL,
                stopped_at timestamptz NULL,
                exit_receipt_json jsonb NULL,
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT component_runtime_bindings_ownership_check
                  CHECK (ownership = ANY (ARRAY['managed'::text, 'external'::text])),
                CONSTRAINT component_runtime_bindings_health_check
                  CHECK (health = ANY (ARRAY[
                    'ready'::text, 'not_ready'::text, 'unsupported'::text,
                    'external'::text, 'unknown'::text, 'not_implemented'::text
                  ]))
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS app.component_runtime_bindings"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.maintenance_steps"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.maintenance_operations"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.installations"))
