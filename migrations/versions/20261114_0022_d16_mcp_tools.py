"""D16: MCP tool servers, catalogs, platform_tool authorizations, operations.

Revision ID: 20261114_0022
Revises: 20261114_0021
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261114_0022"
down_revision: str | None = "20261114_0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_servers (
                id text PRIMARY KEY,
                display_name text NOT NULL,
                owner_principal text NOT NULL,
                status text NOT NULL DEFAULT 'draft',
                config_version integer NOT NULL DEFAULT 1,
                catalog_status text NULL,
                revision integer NOT NULL DEFAULT 1,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT mcp_servers_status_check
                  CHECK (status = ANY (ARRAY[
                    'draft'::text, 'enabled'::text, 'disabled'::text
                  ])),
                CONSTRAINT mcp_servers_catalog_status_check
                  CHECK (
                    catalog_status IS NULL OR catalog_status = ANY (ARRAY[
                      'pending_review'::text, 'active'::text,
                      'stale'::text, 'rejected'::text
                    ])
                  ),
                CONSTRAINT mcp_servers_config_version_check
                  CHECK (config_version >= 1),
                CONSTRAINT mcp_servers_revision_check
                  CHECK (revision >= 1)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_mcp_servers_owner "
            "ON app.mcp_servers (owner_principal, updated_at DESC)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_server_configs (
                id text PRIMARY KEY,
                server_id text NOT NULL
                  REFERENCES app.mcp_servers(id) ON DELETE CASCADE,
                config_version integer NOT NULL,
                config_hash text NOT NULL,
                transport text NOT NULL,
                endpoint_json jsonb NULL,
                stdio_json jsonb NULL,
                network_policy_ref text NULL,
                network_policy_hash text NOT NULL,
                credential_ref text NULL,
                credential_version integer NULL,
                expected_protocols_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                timeouts_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT mcp_server_configs_transport_check
                  CHECK (transport = ANY (ARRAY[
                    'streamable_http'::text, 'stdio'::text
                  ])),
                CONSTRAINT mcp_server_configs_version_check
                  CHECK (config_version >= 1),
                CONSTRAINT mcp_server_configs_transport_shape_check
                  CHECK (
                    (transport = 'streamable_http'
                      AND endpoint_json IS NOT NULL
                      AND stdio_json IS NULL)
                    OR
                    (transport = 'stdio'
                      AND stdio_json IS NOT NULL
                      AND endpoint_json IS NULL)
                  ),
                CONSTRAINT mcp_server_configs_server_version_uq
                  UNIQUE (server_id, config_version)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_catalog_snapshots (
                id text PRIMARY KEY,
                server_id text NOT NULL,
                config_version integer NOT NULL,
                catalog_hash text NOT NULL,
                protocol_version text NOT NULL,
                status text NOT NULL DEFAULT 'pending_review',
                definitions_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                definitions_object_ref text NULL,
                probe_operation_id text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT mcp_catalog_snapshots_config_version_check
                  CHECK (config_version >= 1),
                CONSTRAINT mcp_catalog_snapshots_status_check
                  CHECK (status = ANY (ARRAY[
                    'pending_review'::text, 'active'::text,
                    'stale'::text, 'rejected'::text
                  ])),
                CONSTRAINT mcp_catalog_snapshots_config_fk
                  FOREIGN KEY (server_id, config_version)
                  REFERENCES app.mcp_server_configs(server_id, config_version)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_mcp_catalog_snapshots_server "
            "ON app.mcp_catalog_snapshots (server_id, created_at DESC)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_tool_bindings (
                id text PRIMARY KEY,
                server_id text NOT NULL
                  REFERENCES app.mcp_servers(id) ON DELETE CASCADE,
                snapshot_id text NOT NULL
                  REFERENCES app.mcp_catalog_snapshots(id),
                original_name text NOT NULL,
                definition_hash text NOT NULL,
                effect_class text NOT NULL,
                grant_version integer NOT NULL DEFAULT 1,
                policy_version integer NOT NULL DEFAULT 1,
                max_cost text NULL,
                currency text NULL,
                verified_free boolean NOT NULL DEFAULT false,
                active boolean NOT NULL DEFAULT true,
                activated_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT mcp_tool_bindings_grant_version_check
                  CHECK (grant_version >= 1),
                CONSTRAINT mcp_tool_bindings_policy_version_check
                  CHECK (policy_version >= 1),
                CONSTRAINT mcp_tool_bindings_effect_check
                  CHECK (effect_class = ANY (ARRAY[
                    'read'::text, 'reversible_write'::text,
                    'external_write'::text, 'unknown'::text
                  ])),
                CONSTRAINT mcp_tool_bindings_identity_uq
                  UNIQUE (server_id, original_name, definition_hash, grant_version)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.platform_action_authorizations (
                id text PRIMARY KEY,
                authority text NOT NULL DEFAULT 'platform_tool',
                requester_principal text NOT NULL,
                decided_by text NULL,
                context_kind text NOT NULL,
                run_id text NULL REFERENCES app.runs(id) ON DELETE CASCADE,
                role_id text NULL,
                instance_id text NULL,
                attempt_id text NULL,
                session_ref text NULL,
                workspace_id text NOT NULL,
                action_digest text NOT NULL,
                scope text NOT NULL,
                action_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                grant_version integer NOT NULL DEFAULT 1,
                status text NOT NULL DEFAULT 'pending',
                user_decision text NULL,
                expires_at timestamptz NOT NULL,
                decided_at timestamptz NULL,
                consumed_by_operation_id text NULL,
                consumed_at timestamptz NULL,
                revoked_at timestamptz NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT platform_action_authorizations_authority_check
                  CHECK (authority = 'platform_tool'::text),
                CONSTRAINT platform_action_authorizations_status_check
                  CHECK (status = ANY (ARRAY[
                    'pending'::text, 'approved'::text, 'rejected'::text,
                    'consumed'::text, 'revoked'::text, 'expired'::text
                  ])),
                CONSTRAINT platform_action_authorizations_grant_check
                  CHECK (grant_version >= 1)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_platform_action_auth_digest "
            "ON app.platform_action_authorizations (action_digest)"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_platform_action_auth_run "
            "ON app.platform_action_authorizations (run_id, created_at DESC)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_operations (
                id text PRIMARY KEY,
                kind text NOT NULL,
                status text NOT NULL DEFAULT 'prepared',
                status_version integer NOT NULL DEFAULT 1,
                server_id text NULL
                  REFERENCES app.mcp_servers(id) ON DELETE SET NULL,
                tool_binding_id text NULL
                  REFERENCES app.mcp_tool_bindings(id),
                run_id text NULL REFERENCES app.runs(id) ON DELETE CASCADE,
                instance_id text NULL,
                attempt_id text NULL,
                generation integer NULL,
                action_digest text NULL,
                grant_id text NULL
                  REFERENCES app.platform_action_authorizations(id),
                effect_class text NULL,
                arguments_hash text NULL,
                arguments_json jsonb NULL,
                input_manifest_json jsonb NULL,
                idempotency_domain text NOT NULL,
                idempotency_key text NOT NULL,
                request_hash text NOT NULL,
                budget_reservation_id text NULL,
                error_code text NULL,
                result_id text NULL,
                created_by text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT mcp_operations_kind_check
                  CHECK (kind = ANY (ARRAY[
                    'probe'::text, 'call'::text, 'reconcile'::text, 'close'::text
                  ])),
                CONSTRAINT mcp_operations_status_version_check
                  CHECK (status_version >= 1),
                CONSTRAINT mcp_operations_idempotency_uq
                  UNIQUE (idempotency_domain, idempotency_key)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_mcp_operations_server_status "
            "ON app.mcp_operations (server_id, status)"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_mcp_operations_run "
            "ON app.mcp_operations (run_id, created_at DESC)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_attempts (
                id text PRIMARY KEY,
                operation_id text NOT NULL
                  REFERENCES app.mcp_operations(id) ON DELETE CASCADE,
                attempt_no integer NOT NULL,
                claim_epoch integer NOT NULL DEFAULT 0,
                lease_expires_at timestamptz NULL,
                dispatch_id text NULL,
                armed boolean NOT NULL DEFAULT false,
                send_receipt_json jsonb NULL,
                protocol_request_id text NULL,
                connector_instance_id text NULL,
                effect_certainty text NOT NULL DEFAULT 'unknown',
                started_at timestamptz NULL,
                finished_at timestamptz NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT mcp_attempts_no_check CHECK (attempt_no >= 1),
                CONSTRAINT mcp_attempts_operation_no_uq
                  UNIQUE (operation_id, attempt_no),
                CONSTRAINT mcp_attempts_dispatch_uq UNIQUE (dispatch_id)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_connection_leases (
                id text PRIMARY KEY,
                server_id text NOT NULL,
                config_version integer NOT NULL,
                credential_version integer NULL,
                subject_principal text NOT NULL,
                security_domain text NOT NULL,
                connector_instance_id text NOT NULL,
                runtime_process_ref text NULL,
                session_security_ref text NULL,
                epoch integer NOT NULL DEFAULT 0,
                expires_at timestamptz NOT NULL,
                closed_at timestamptz NULL,
                residue_checked_at timestamptz NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT mcp_connection_leases_epoch_check CHECK (epoch >= 0),
                CONSTRAINT mcp_connection_leases_config_fk
                  FOREIGN KEY (server_id, config_version)
                  REFERENCES app.mcp_server_configs(server_id, config_version)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_results (
                id text PRIMARY KEY,
                operation_id text NOT NULL
                  REFERENCES app.mcp_operations(id) ON DELETE CASCADE,
                attempt_id text NOT NULL
                  REFERENCES app.mcp_attempts(id),
                manifest_ref text NULL,
                result_bytes_hash text NULL,
                structured_hash text NULL,
                is_error boolean NOT NULL DEFAULT false,
                validation_status text NOT NULL,
                effect_certainty text NOT NULL,
                output_object_refs_json jsonb NOT NULL DEFAULT '[]'::jsonb,
                provenance_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT mcp_results_attempt_uq
                  UNIQUE (operation_id, attempt_id)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_usage_records (
                id text PRIMARY KEY,
                operation_id text NOT NULL
                  REFERENCES app.mcp_operations(id) ON DELETE CASCADE,
                attempt_id text NULL,
                reservation_id text NULL,
                certainty text NOT NULL,
                amount text NULL,
                currency text NULL,
                price_version text NULL,
                source text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.mcp_audit_events (
                id text PRIMARY KEY,
                action text NOT NULL,
                actor text NOT NULL,
                request_id text NULL,
                server_id text NULL
                  REFERENCES app.mcp_servers(id) ON DELETE SET NULL,
                operation_id text NULL,
                reason_code text NULL,
                summary_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT mcp_audit_events_action_check
                  CHECK (action = ANY (ARRAY[
                    'register'::text, 'probe'::text, 'activate'::text,
                    'revoke'::text, 'cancel'::text, 'recover'::text, 'decide'::text
                  ]))
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_mcp_audit_events_server "
            "ON app.mcp_audit_events (server_id, created_at DESC)"
        )
    )


def downgrade() -> None:
    raise NotImplementedError("D16 MCP tools migration does not support downgrade")
