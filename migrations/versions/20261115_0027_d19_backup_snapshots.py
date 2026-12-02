"""D19 B: backup snapshots / files / policies.

Revision ID: 20261115_0027
Revises: 20261115_0026
Create Date: 2026-11-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261115_0027"
down_revision: str | None = "20261115_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.backup_snapshots (
                id text PRIMARY KEY,
                status text NOT NULL,
                inventory_id text NULL,
                cutoff_at timestamptz NULL,
                ciphertext_manifest_hash text NULL,
                storage_backend text NOT NULL DEFAULT 'unavailable',
                storage_uri text NULL,
                key_ref text NULL,
                trust_root_ref text NULL,
                parent_snapshot_id text NULL,
                verified boolean NOT NULL DEFAULT false,
                partial boolean NOT NULL DEFAULT false,
                detail text NULL,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT backup_snapshots_status_check
                  CHECK (status = ANY (ARRAY[
                    'planning'::text, 'freezing'::text, 'dumping'::text,
                    'encrypting'::text, 'verifying'::text, 'verified'::text,
                    'partial'::text, 'failed'::text, 'unavailable'::text
                  ])),
                CONSTRAINT backup_snapshots_backend_check
                  CHECK (storage_backend = ANY (ARRAY[
                    'local_directory'::text, 'unavailable'::text, 'unsupported'::text
                  ])),
                CONSTRAINT backup_snapshots_partial_verified_check
                  CHECK (NOT (partial AND verified))
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.backup_files (
                id text PRIMARY KEY,
                snapshot_id text NOT NULL,
                relative_path text NOT NULL,
                sha256 text NOT NULL,
                size_bytes integer NOT NULL DEFAULT 0,
                kind text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT backup_files_kind_check
                  CHECK (kind = ANY (ARRAY[
                    'inventory'::text, 'database'::text, 'object'::text,
                    'workspace'::text, 'ciphertext'::text, 'manifest'::text, 'other'::text
                  ])),
                CONSTRAINT backup_files_snapshot_path_uq UNIQUE (snapshot_id, relative_path)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.backup_policies (
                id text PRIMARY KEY,
                policy_version text NOT NULL,
                daily_enabled boolean NOT NULL DEFAULT false,
                pre_upgrade_required boolean NOT NULL DEFAULT true,
                max_concurrent integer NOT NULL DEFAULT 1,
                timezone text NOT NULL DEFAULT 'UTC',
                retain_verified_days integer NOT NULL DEFAULT 7,
                retain_minimum_verified integer NOT NULL DEFAULT 1,
                schedule_authorized boolean NOT NULL DEFAULT false,
                last_verified_snapshot_id text NULL,
                last_success_at timestamptz NULL,
                last_failure_reason text NULL,
                body_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT backup_policies_concurrent_check CHECK (max_concurrent = 1),
                CONSTRAINT backup_policies_retain_check
                  CHECK (retain_verified_days >= 1 AND retain_minimum_verified >= 1)
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS app.backup_files"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.backup_policies"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.backup_snapshots"))
