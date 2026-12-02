"""D19 D: restore_drills evidence table.

Revision ID: 20261115_0029
Revises: 20261115_0028
Create Date: 2026-11-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261115_0029"
down_revision: str | None = "20261115_0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.restore_drills (
                id text PRIMARY KEY,
                source_snapshot_id text NULL,
                source_manifest_hash text NULL,
                target_state_dir text NOT NULL,
                status text NOT NULL,
                backup_exit_zero_alone boolean NOT NULL DEFAULT false,
                checks_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                timing_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                objectives_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                dispatch_opened boolean NOT NULL DEFAULT false,
                detail text NULL,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT restore_drills_status_check
                  CHECK (status = ANY (ARRAY[
                    'planned'::text, 'running'::text, 'passed'::text,
                    'partial'::text, 'failed'::text, 'not_measured'::text
                  ])),
                CONSTRAINT restore_drills_exit_zero_pass_check
                  CHECK (NOT (backup_exit_zero_alone AND status = 'passed'))
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS app.restore_drills"))
