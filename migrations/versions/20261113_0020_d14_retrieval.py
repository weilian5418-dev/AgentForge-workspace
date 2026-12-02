"""D14: versioned retrieval sources, generations, context packs.

Revision ID: 20261113_0020
Revises: 20261113_0019
Create Date: 2026-11-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261113_0020"
down_revision: str | None = "20261113_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("CREATE SCHEMA IF NOT EXISTS index"))

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.retrieval_sources (
                id text PRIMARY KEY,
                project_id text NOT NULL,
                kind text NOT NULL,
                source_ref text NOT NULL,
                source_version text NULL,
                baseline_id text NULL,
                candidate_id text NULL,
                integration_version_id text NULL,
                document_bundle_id text NULL,
                upload_id text NULL,
                workspace_id text NULL,
                attempt_id text NULL,
                execution_generation integer NULL,
                environment_id text NULL,
                manifest_object_ref text NULL,
                manifest_hash text NOT NULL,
                binding_hash text NOT NULL,
                classification text NOT NULL DEFAULT 'project_internal',
                evidence_status text NOT NULL DEFAULT 'not_verified',
                snapshot_policy_version text NOT NULL DEFAULT 'source-policy-v1',
                status text NOT NULL DEFAULT 'ready',
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT retrieval_sources_binding_unique UNIQUE (project_id, binding_hash)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_retrieval_sources_project_kind "
            "ON app.retrieval_sources (project_id, kind)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.retrieval_operations (
                id text PRIMARY KEY,
                source_id text NOT NULL,
                project_id text NOT NULL,
                operation_kind text NOT NULL,
                request_key text NOT NULL,
                request_hash text NOT NULL,
                extractor_profile_hash text NULL,
                parser_profile_hash text NULL,
                index_policy_hash text NULL,
                status text NOT NULL,
                claim_token text NULL,
                dispatch_started_at timestamptz NULL,
                result_generation_id text NULL,
                error_code text NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT retrieval_operations_request_key_unique UNIQUE (request_key),
                CONSTRAINT retrieval_operations_source_fkey
                  FOREIGN KEY (source_id) REFERENCES app.retrieval_sources (id)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_retrieval_operations_source_status "
            "ON app.retrieval_operations (source_id, status)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.retrieval_generations (
                id text PRIMARY KEY,
                source_id text NOT NULL,
                source_manifest_hash text NOT NULL,
                extractor_profile_hash text NOT NULL,
                parser_profile_hash text NOT NULL,
                index_policy_hash text NOT NULL,
                status text NOT NULL,
                coverage_ref text NULL,
                materialization_ref text NULL,
                completed_at timestamptz NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT retrieval_generations_source_fkey
                  FOREIGN KEY (source_id) REFERENCES app.retrieval_sources (id)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_retrieval_generations_source_status "
            "ON app.retrieval_generations (source_id, status)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.context_packs (
                id text PRIMARY KEY,
                project_id text NOT NULL,
                run_id text NOT NULL,
                recipient_kind text NOT NULL,
                recipient_principal_id text NOT NULL,
                recipient_instance_id text NULL,
                recipient_attempt_id text NULL,
                recipient_session_id text NULL,
                recipient_assignment_version integer NULL,
                recipient_execution_generation integer NULL,
                recipient_grant_version integer NULL,
                source_versions_hash text NOT NULL,
                policy_hash text NOT NULL,
                pack_hash text NOT NULL,
                manifest_object_ref text NULL,
                status text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                expires_at timestamptz NULL,
                CONSTRAINT context_packs_pack_hash_unique UNIQUE (pack_hash)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_context_packs_run_recipient "
            "ON app.context_packs (run_id, recipient_principal_id)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.context_summaries (
                id text PRIMARY KEY,
                pack_id text NOT NULL,
                strategy text NOT NULL,
                strategy_version text NOT NULL,
                summary_ref text NULL,
                summary_hash text NOT NULL,
                source_digest text NOT NULL,
                model_call_id text NULL,
                coverage_ref text NULL,
                status text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT context_summaries_pack_fkey
                  FOREIGN KEY (pack_id) REFERENCES app.context_packs (id)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.context_dependencies (
                id text PRIMARY KEY,
                dependent_kind text NOT NULL,
                dependent_id text NOT NULL,
                source_id text NOT NULL,
                file_id text NULL,
                content_hash text NULL,
                contract_ref text NULL,
                contract_hash text NULL,
                dependency_kind text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_context_dependencies_dependent "
            "ON app.context_dependencies (dependent_kind, dependent_id)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS app.context_transfers (
                id text PRIMARY KEY,
                pack_id text NOT NULL,
                pack_hash text NOT NULL,
                recipient_kind text NOT NULL,
                recipient_principal_id text NOT NULL,
                recipient_instance_id text NULL,
                channel text NOT NULL,
                operation_id text NULL,
                actual_manifest_ref text NULL,
                state text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT context_transfers_pack_fkey
                  FOREIGN KEY (pack_id) REFERENCES app.context_packs (id)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS index.retrieval_files (
                generation_id text NOT NULL,
                file_id text NOT NULL,
                path text NOT NULL,
                raw_hash text NOT NULL,
                extracted_hash text NULL,
                encoding text NULL,
                extractor_version text NULL,
                status text NOT NULL,
                exclusion_reason text NULL,
                PRIMARY KEY (generation_id, file_id)
            )
            """
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_index_retrieval_files_path "
            "ON index.retrieval_files (generation_id, path)"
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS index.retrieval_chunks (
                generation_id text NOT NULL,
                chunk_id text NOT NULL,
                file_id text NOT NULL,
                raw_start integer NOT NULL,
                raw_end integer NOT NULL,
                extracted_start integer NULL,
                extracted_end integer NULL,
                kind text NOT NULL,
                symbol_key text NULL,
                text_hash text NOT NULL,
                chunk_ref text NULL,
                PRIMARY KEY (generation_id, chunk_id)
            )
            """
        )
    )

    op.execute(
        sa.text(
            """
            CREATE TABLE IF NOT EXISTS index.retrieval_symbols (
                generation_id text NOT NULL,
                symbol_id text NOT NULL,
                file_id text NOT NULL,
                symbol_key text NOT NULL,
                symbol_name text NOT NULL,
                symbol_kind text NOT NULL,
                parent_symbol_key text NULL,
                range_start integer NOT NULL,
                range_end integer NOT NULL,
                grammar_version text NULL,
                parse_status text NOT NULL,
                PRIMARY KEY (generation_id, symbol_id)
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS index.retrieval_symbols"))
    op.execute(sa.text("DROP TABLE IF EXISTS index.retrieval_chunks"))
    op.execute(sa.text("DROP TABLE IF EXISTS index.retrieval_files"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.context_transfers"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.context_dependencies"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.context_summaries"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.context_packs"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.retrieval_generations"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.retrieval_operations"))
    op.execute(sa.text("DROP TABLE IF EXISTS app.retrieval_sources"))
