"""D17: optional builtin executor tables + product_kind + model structured results.

Revision ID: 20261114_0023
Revises: 20261114_0022
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261114_0023"
down_revision: str | None = "20261114_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Allow platform_builtin authority alongside MCP platform_tool (D17-08).
    op.execute(
        sa.text(
            "ALTER TABLE app.platform_action_authorizations "
            "DROP CONSTRAINT IF EXISTS platform_action_authorizations_authority_check"
        )
    )
    op.execute(
        sa.text(
            """
            ALTER TABLE app.platform_action_authorizations
              ADD CONSTRAINT platform_action_authorizations_authority_check
              CHECK (authority = ANY (ARRAY[
                'platform_tool'::text, 'platform_builtin'::text
              ]))
            """
        )
    )

    op.execute(
        sa.text(
            """
            ALTER TABLE app.agent_products
              ADD COLUMN IF NOT EXISTS product_kind text NOT NULL DEFAULT 'external'
            """
        )
    )
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
              IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'agent_products_product_kind_check'
              ) THEN
                ALTER TABLE app.agent_products
                  ADD CONSTRAINT agent_products_product_kind_check
                  CHECK (product_kind = ANY (ARRAY[
                    'external'::text, 'platform_builtin'::text
                  ]));
              END IF;
            END $$
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE app.agent_products
               SET product_kind = 'platform_builtin'
             WHERE id = 'agentforge_builtin'
            """
        )
    )

    op.execute(
        sa.text(
            """
            ALTER TABLE app.model_calls
              ADD COLUMN IF NOT EXISTS result_finish_reason text NULL,
              ADD COLUMN IF NOT EXISTS result_tool_calls_json jsonb NULL,
              ADD COLUMN IF NOT EXISTS structured_result_version integer NULL
            """
        )
    )
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
              IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'model_calls_structured_result_version_check'
              ) THEN
                ALTER TABLE app.model_calls
                  ADD CONSTRAINT model_calls_structured_result_version_check
                  CHECK (
                    structured_result_version IS NULL
                    OR structured_result_version >= 1
                  );
              END IF;
            END $$
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.builtin_executor_profiles (
                id text PRIMARY KEY,
                config_version integer NOT NULL,
                config_hash text NOT NULL,
                engine text NOT NULL,
                framework_fingerprint text NOT NULL,
                provider_profile_ref text NULL,
                toolset_version text NOT NULL,
                execution_environment text NOT NULL,
                limits_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                features_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                delegation_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                policy_refs_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                checkpoint_format_version integer NOT NULL DEFAULT 1,
                enabled boolean NOT NULL DEFAULT false,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT builtin_executor_profiles_config_version_check
                  CHECK (config_version >= 1),
                CONSTRAINT builtin_executor_profiles_checkpoint_version_check
                  CHECK (checkpoint_format_version >= 1),
                CONSTRAINT builtin_executor_profiles_engine_check
                  CHECK (engine = 'langchain_bounded_v1'),
                CONSTRAINT builtin_executor_profiles_id_version_uq
                  UNIQUE (id, config_version)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.builtin_sessions (
                id text PRIMARY KEY,
                session_ref text NOT NULL,
                native_session_id text NULL
                  REFERENCES app.native_sessions(id) ON DELETE SET NULL,
                instance_id text NOT NULL
                  REFERENCES app.agent_instances(id) ON DELETE CASCADE,
                workspace_id text NOT NULL,
                environment_id text NOT NULL,
                profile_id text NOT NULL,
                profile_config_version integer NOT NULL,
                run_id text NULL,
                plan_version integer NULL,
                assignment_version integer NULL,
                instance_attempt_id text NULL
                  REFERENCES app.instance_attempts(id) ON DELETE SET NULL,
                execution_generation integer NOT NULL DEFAULT 1,
                thread_namespace text NOT NULL,
                worker_epoch integer NOT NULL DEFAULT 0,
                status text NOT NULL DEFAULT 'created',
                control_request text NULL,
                engine text NOT NULL,
                toolset_version text NOT NULL,
                framework_fingerprint text NOT NULL,
                checkpoint_format_version integer NOT NULL DEFAULT 1,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                closed_at timestamptz NULL,
                CONSTRAINT builtin_sessions_session_ref_uq UNIQUE (session_ref),
                CONSTRAINT builtin_sessions_profile_version_check
                  CHECK (profile_config_version >= 1),
                CONSTRAINT builtin_sessions_generation_check
                  CHECK (execution_generation >= 1),
                CONSTRAINT builtin_sessions_epoch_check
                  CHECK (worker_epoch >= 0),
                CONSTRAINT builtin_sessions_status_check
                  CHECK (status = ANY (ARRAY[
                    'created'::text, 'active'::text, 'waiting'::text,
                    'quiescing'::text, 'stopped'::text, 'closed'::text,
                    'needs_reconciliation'::text, 'failed'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_builtin_sessions_instance "
            "ON app.builtin_sessions (instance_id, updated_at DESC)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.builtin_steps (
                id text PRIMARY KEY,
                session_id text NOT NULL
                  REFERENCES app.builtin_sessions(id) ON DELETE CASCADE,
                instance_attempt_id text NULL,
                logical_step_id text NOT NULL,
                kind text NOT NULL,
                status text NOT NULL,
                request_hash text NOT NULL,
                graph_tool_call_id text NULL,
                model_call_id text NULL,
                tool_operation_ref text NULL,
                input_object_ref text NULL,
                result_object_ref text NULL,
                error_code text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT builtin_steps_session_attempt_step_uq
                  UNIQUE (session_id, instance_attempt_id, logical_step_id),
                CONSTRAINT builtin_steps_kind_check
                  CHECK (kind = ANY (ARRAY[
                    'model'::text, 'tool'::text, 'finish'::text,
                    'wait'::text, 'summary'::text
                  ])),
                CONSTRAINT builtin_steps_status_check
                  CHECK (status = ANY (ARRAY[
                    'prepared'::text, 'dispatched'::text, 'succeeded'::text,
                    'failed'::text, 'waiting'::text, 'unknown'::text,
                    'canceled'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_builtin_steps_session "
            "ON app.builtin_steps (session_id, created_at)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.builtin_inbox (
                id text PRIMARY KEY,
                session_id text NOT NULL
                  REFERENCES app.builtin_sessions(id) ON DELETE CASCADE,
                delivery_id text NOT NULL,
                message_id text NULL,
                message_type text NOT NULL,
                payload_ref text NULL,
                receipt_ref text NOT NULL,
                status text NOT NULL DEFAULT 'received',
                consumed_at timestamptz NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT builtin_inbox_delivery_uq UNIQUE (delivery_id),
                CONSTRAINT builtin_inbox_status_check
                  CHECK (status = ANY (ARRAY[
                    'received'::text, 'queued'::text, 'consumed'::text,
                    'rejected'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_builtin_inbox_session "
            "ON app.builtin_inbox (session_id, created_at)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.builtin_waits (
                id text PRIMARY KEY,
                session_id text NOT NULL
                  REFERENCES app.builtin_sessions(id) ON DELETE CASCADE,
                wait_kind text NOT NULL,
                request_id text NOT NULL,
                action_digest text NULL,
                decision_version integer NULL,
                status text NOT NULL DEFAULT 'open',
                expires_at timestamptz NULL,
                wake_payload_ref text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                resolved_at timestamptz NULL,
                CONSTRAINT builtin_waits_request_uq UNIQUE (session_id, request_id),
                CONSTRAINT builtin_waits_status_check
                  CHECK (status = ANY (ARRAY[
                    'open'::text, 'resolved'::text, 'expired'::text, 'canceled'::text
                  ]))
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.builtin_session_leases (
                session_id text PRIMARY KEY
                  REFERENCES app.builtin_sessions(id) ON DELETE CASCADE,
                owner text NULL,
                epoch integer NOT NULL DEFAULT 0,
                expires_at timestamptz NULL,
                cas_version integer NOT NULL DEFAULT 1,
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT builtin_session_leases_epoch_check CHECK (epoch >= 0),
                CONSTRAINT builtin_session_leases_cas_check CHECK (cas_version >= 1)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.builtin_events (
                id text PRIMARY KEY,
                session_id text NOT NULL
                  REFERENCES app.builtin_sessions(id) ON DELETE CASCADE,
                sequence integer NOT NULL,
                event_type text NOT NULL,
                payload_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT builtin_events_session_seq_uq UNIQUE (session_id, sequence),
                CONSTRAINT builtin_events_sequence_check CHECK (sequence >= 1)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.builtin_stop_reports (
                id text PRIMARY KEY,
                session_id text NOT NULL
                  REFERENCES app.builtin_sessions(id) ON DELETE CASCADE,
                instance_id text NOT NULL,
                instance_attempt_id text NULL,
                workspace_id text NOT NULL,
                execution_generation integer NOT NULL,
                worker_epoch integer NOT NULL,
                checked_at timestamptz NOT NULL,
                stop_request_ref text NULL,
                evidence_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                evidence_hash text NOT NULL,
                writes_quiesced boolean NULL,
                unknown_reasons_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    )


def downgrade() -> None:
    for table in (
        "builtin_stop_reports",
        "builtin_events",
        "builtin_session_leases",
        "builtin_waits",
        "builtin_inbox",
        "builtin_steps",
        "builtin_sessions",
        "builtin_executor_profiles",
    ):
        op.execute(sa.text(f"DROP TABLE IF EXISTS app.{table} CASCADE"))
    op.execute(
        sa.text(
            """
            ALTER TABLE app.model_calls
              DROP COLUMN IF EXISTS result_finish_reason,
              DROP COLUMN IF EXISTS result_tool_calls_json,
              DROP COLUMN IF EXISTS structured_result_version
            """
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE app.agent_products DROP CONSTRAINT IF EXISTS "
            "agent_products_product_kind_check"
        )
    )
    op.execute(sa.text("ALTER TABLE app.agent_products DROP COLUMN IF EXISTS product_kind"))
