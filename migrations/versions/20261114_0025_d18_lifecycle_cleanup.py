"""D18 D: resource pins + cleanup plans/operations.

Revision ID: 20261114_0025
Revises: 20261114_0024
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261114_0025"
down_revision: str | None = "20261114_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.resource_pins (
                id text PRIMARY KEY,
                pin_kind text NOT NULL,
                pin_version integer NOT NULL DEFAULT 1,
                roots_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                expires_at timestamptz NULL,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT resource_pins_kind_check
                  CHECK (pin_kind = ANY (ARRAY[
                    'backup'::text, 'read'::text, 'hold'::text, 'manual'::text
                  ])),
                CONSTRAINT resource_pins_version_check CHECK (pin_version >= 1)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.cleanup_plans (
                id text PRIMARY KEY,
                preview_hash text NOT NULL UNIQUE,
                policy_version text NOT NULL,
                scope text NOT NULL,
                coverage text NOT NULL,
                physical_delete_allowed boolean NOT NULL DEFAULT false,
                items_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                candidate_state_mutated boolean NOT NULL DEFAULT false,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT cleanup_plans_coverage_check
                  CHECK (coverage = ANY (ARRAY[
                    'complete'::text, 'incomplete'::text, 'unknown'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.cleanup_operations (
                id text PRIMARY KEY,
                preview_id text NOT NULL,
                preview_hash text NOT NULL,
                status text NOT NULL,
                deleted_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                protected_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                failed_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                bytes_deleted integer NOT NULL DEFAULT 0,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT cleanup_operations_status_check
                  CHECK (status = ANY (ARRAY[
                    'preview'::text, 'approved'::text, 'marking'::text,
                    'deleting'::text, 'completed'::text, 'failed'::text, 'partial'::text
                  ]))
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS app.cleanup_operations"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.cleanup_plans"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.resource_pins"))
