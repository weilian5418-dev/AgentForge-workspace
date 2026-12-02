"""D19 C: restore_cases, quarantine items, secret rotations.

Revision ID: 20261115_0028
Revises: 20261115_0027
Create Date: 2026-11-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261115_0028"
down_revision: str | None = "20261115_0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.restore_cases (
                id text PRIMARY KEY,
                plan_hash text NOT NULL,
                source_snapshot_id text NOT NULL,
                target_state_dir text NOT NULL,
                target_db_fingerprint text NOT NULL,
                status text NOT NULL,
                gate_mode text NOT NULL DEFAULT 'blocked',
                blockers_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT restore_cases_status_check
                  CHECK (status = ANY (ARRAY[
                    'prepared'::text, 'blocked'::text, 'rejected'::text,
                    'applied_partial'::text, 'failed'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.restore_observations (
                id text PRIMARY KEY,
                case_id text NOT NULL,
                kind text NOT NULL,
                status text NOT NULL,
                detail text NULL,
                body_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT restore_observations_status_check
                  CHECK (status = ANY (ARRAY[
                    'ok'::text, 'blocked'::text, 'unknown'::text, 'failed'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.recovery_quarantine_items (
                id text PRIMARY KEY,
                installation_id text NOT NULL,
                restore_epoch integer NOT NULL DEFAULT 1,
                source_kind text NOT NULL,
                source_id text NOT NULL,
                disposition text NOT NULL,
                send_deterministic boolean NULL,
                source_stopped_evidence text NULL,
                mapped_operation_id text NULL,
                detail text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT recovery_quarantine_disposition_check
                  CHECK (disposition = ANY (ARRAY[
                    'quarantined'::text, 'unknown'::text, 'observe_only'::text,
                    'requires_new_operation'::text, 'blocked'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.secret_rotation_operations (
                id text PRIMARY KEY,
                purpose text NOT NULL,
                secret_ref text NOT NULL,
                key_version integer NOT NULL DEFAULT 1,
                status text NOT NULL,
                old_revoked boolean NOT NULL DEFAULT false,
                backup_decrypt_key_retained boolean NULL,
                detail text NULL,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT secret_rotation_status_check
                  CHECK (status = ANY (ARRAY[
                    'prepared'::text, 'committed'::text, 'revoking_old'::text,
                    'verified'::text, 'failed'::text, 'irrecoverable'::text
                  ])),
                CONSTRAINT secret_rotation_key_version_check CHECK (key_version >= 1)
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS app.secret_rotation_operations"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.recovery_quarantine_items"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.restore_observations"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.restore_cases"))
