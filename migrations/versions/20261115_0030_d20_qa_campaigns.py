"""D20 A: qa_campaigns / qa_case_runs / qa_gate_evaluations.

Revision ID: 20261115_0030
Revises: 20261115_0029
Create Date: 2026-11-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261115_0030"
down_revision: str | None = "20261115_0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.qa_campaigns (
                id text PRIMARY KEY,
                plan_hash text NOT NULL,
                candidate_id text NOT NULL,
                scope_id text NOT NULL,
                policy_version text NOT NULL,
                execute boolean NOT NULL DEFAULT false,
                authorization_status text NOT NULL,
                lane_policy_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                status text NOT NULL DEFAULT 'planned',
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT qa_campaigns_auth_check
                  CHECK (authorization_status = ANY (ARRAY[
                    'not_authorized'::text, 'authorized'::text,
                    'blocked'::text, 'expired'::text
                  ])),
                CONSTRAINT qa_campaigns_status_check
                  CHECK (status = ANY (ARRAY[
                    'planned'::text, 'running'::text, 'blocked'::text,
                    'completed'::text, 'failed'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.qa_case_runs (
                id text PRIMARY KEY,
                campaign_id text NOT NULL,
                test_case_id text NOT NULL,
                requirement_id text NOT NULL,
                status text NOT NULL,
                run_id text NULL,
                reason text NULL,
                attempt integer NOT NULL DEFAULT 1,
                body_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT qa_case_runs_status_check
                  CHECK (status = ANY (ARRAY[
                    'not_run'::text, 'started'::text, 'blocked'::text,
                    'unknown'::text, 'passed'::text, 'failed'::text, 'stopped'::text
                  ])),
                CONSTRAINT qa_case_runs_campaign_case_attempt_uq
                  UNIQUE (campaign_id, test_case_id, attempt)
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.qa_gate_evaluations (
                id text PRIMARY KEY,
                campaign_id text NULL,
                candidate_id text NOT NULL,
                scope_hash text NOT NULL,
                evidence_set_hash text NOT NULL,
                decision text NOT NULL,
                release_eligible boolean NOT NULL DEFAULT false,
                published boolean NOT NULL DEFAULT false,
                findings_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT qa_gate_evaluations_decision_check
                  CHECK (decision = ANY (ARRAY[
                    'passed'::text, 'needs_fix'::text,
                    'needs_verification'::text, 'optional_n_a'::text
                  ])),
                CONSTRAINT qa_gate_evaluations_publish_check
                  CHECK (NOT (published AND NOT release_eligible))
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS app.qa_gate_evaluations"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.qa_case_runs"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.qa_campaigns"))
