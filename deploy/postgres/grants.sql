-- AgentForge role grants for app / queue / graph / index.
-- Run as a privileged role (e.g. agentforge) after schema objects exist.
-- Migrator retains DDL; resident services must not receive migrator credentials.

BEGIN;

-- Schema usage
GRANT USAGE ON SCHEMA app TO agentforge_api, agentforge_driver;
REVOKE ALL ON SCHEMA app FROM agentforge_worker;
GRANT USAGE ON SCHEMA queue TO agentforge_driver, agentforge_worker, agentforge_migrator;
GRANT USAGE ON SCHEMA graph TO agentforge_driver, agentforge_worker, agentforge_migrator;
GRANT USAGE ON SCHEMA index TO agentforge_migrator, agentforge_driver;
-- Ordinary workers do not get index schema USAGE (no sensitive derived fulltext).
REVOKE ALL ON SCHEMA index FROM agentforge_worker;

-- Default privileges for future app tables created by migrator
ALTER DEFAULT PRIVILEGES FOR ROLE agentforge_migrator IN SCHEMA app
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO agentforge_api, agentforge_driver;
ALTER DEFAULT PRIVILEGES FOR ROLE agentforge_migrator IN SCHEMA app
  GRANT USAGE, SELECT ON SEQUENCES TO agentforge_api, agentforge_driver;
ALTER DEFAULT PRIVILEGES FOR ROLE agentforge_migrator IN SCHEMA queue
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO agentforge_driver, agentforge_worker;
ALTER DEFAULT PRIVILEGES FOR ROLE agentforge_migrator IN SCHEMA queue
  GRANT USAGE, SELECT ON SEQUENCES TO agentforge_driver, agentforge_worker;

-- Core app DML for API and Driver (explicit list; no DDL)
GRANT SELECT, INSERT, UPDATE, DELETE ON
  app.projects,
  app.runs,
  app.plans,
  app.work_packages,
  app.task_attempts,
  app.events,
  app.outbox,
  app.run_leases,
  app.idempotency_requests,
  app.async_operations,
  app.provider_profiles,
  app.model_authorization_grants,
  app.context_manifests,
  app.budget_accounts,
  app.budget_reservations,
  app.model_calls,
  app.model_attempts,
  app.usage_records,
  app.settlement_records,
  app.provider_capability_checks,
  app.agent_products,
  app.agent_installations,
  app.agent_profiles,
  app.capability_checks,
  app.approval_mappings,
  app.runner_operations,
  app.content_objects,
  app.artifact_candidates,
  app.artifact_validation_reports,
  app.artifact_publications,
  app.git_dirty_snapshots,
  app.git_workspaces,
  app.git_workspace_snapshots,
  app.git_integrations,
  app.planning_contexts,
  app.plan_proposals,
  app.plan_confirmation_requests,
  app.plan_decisions,
  app.role_assignments,
  app.agent_instances,
  app.native_sessions,
  app.instance_operations,
  app.instance_attempts,
  app.execution_requests,
  app.collaboration_messages,
  app.message_deliveries,
  app.delivery_attempts,
  app.protocol_requests,
  app.native_event_receipts,
  app.stages,
  app.stage_submissions,
  app.candidate_sets,
  app.review_cycles,
  app.review_requests,
  app.review_reports,
  app.stage_user_decisions,
  app.gate_decisions,
  app.rework_orders,
  app.release_records,
  app.evidence_fingerprints,
  app.driver_threads,
  app.scheduler_operations,
  app.run_waits,
  app.run_wake_signals,
  app.recovery_cases,
  app.recovery_observations,
  app.recovery_decisions,
  app.platform_admission,
  app.event_replay_windows,
  app.integration_selections,
  app.integration_builds,
  app.integration_versions,
  app.integration_validation_cycles,
  app.integration_check_runs,
  app.integration_check_reports,
  app.integration_review_requests,
  app.integration_review_reports,
  app.delivery_manifests,
  app.run_deliveries,
  app.acceptance_decisions,
  app.document_bundles,
  app.document_operations,
  app.document_render_reports,
  app.retrieval_sources,
  app.retrieval_operations,
  app.retrieval_generations,
  app.context_packs,
  app.context_summaries,
  app.context_dependencies,
  app.context_transfers,
  app.collaboration_templates,
  app.collaboration_template_versions,
  app.template_previews,
  app.template_applications,
  app.template_audit_events,
  app.mcp_servers,
  app.mcp_server_configs,
  app.mcp_catalog_snapshots,
  app.mcp_tool_bindings,
  app.platform_action_authorizations,
  app.mcp_operations,
  app.mcp_attempts,
  app.mcp_connection_leases,
  app.mcp_results,
  app.mcp_usage_records,
  app.mcp_audit_events,
  app.builtin_executor_profiles,
  app.builtin_sessions,
  app.builtin_steps,
  app.builtin_inbox,
  app.builtin_waits,
  app.builtin_session_leases,
  app.builtin_events,
  app.builtin_stop_reports,
  app.evidence_bundles,
  app.evidence_projection_offsets,
  app.diagnostic_capture_grants,
  app.admin_audit_events,
  app.metric_goal_sets,
  app.resource_pins,
  app.cleanup_plans,
  app.cleanup_operations,
  app.installations,
  app.maintenance_operations,
  app.maintenance_steps,
  app.component_runtime_bindings,
  app.backup_snapshots,
  app.backup_files,
  app.backup_policies,
  app.restore_cases,
  app.restore_observations,
  app.recovery_quarantine_items,
  app.secret_rotation_operations,
  app.restore_drills,
  app.qa_campaigns,
  app.qa_case_runs,
  app.qa_gate_evaluations
TO agentforge_api, agentforge_driver;

-- Index derived projections: driver/control process only (rebuildable; still sensitive).
GRANT SELECT, INSERT, UPDATE, DELETE ON
  index.retrieval_files,
  index.retrieval_chunks,
  index.retrieval_symbols
TO agentforge_driver;
ALTER DEFAULT PRIVILEGES FOR ROLE agentforge_migrator IN SCHEMA index
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO agentforge_driver;
REVOKE ALL ON ALL TABLES IN SCHEMA index FROM agentforge_worker;
REVOKE ALL ON ALL TABLES IN SCHEMA index FROM agentforge_api;

-- Graph checkpoint DML is driver-only (PostgresSaver tables installed separately).
-- Ordinary workers must not write checkpoints.
REVOKE ALL ON ALL TABLES IN SCHEMA graph FROM agentforge_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA graph TO agentforge_driver;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA graph TO agentforge_driver;

-- Queue transport DML (driver + worker). API must not hold queue credentials.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA queue
  TO agentforge_driver, agentforge_worker;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA queue
  TO agentforge_driver, agentforge_worker;

-- Historical migration audit: read-only for services
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON app.schema_migrations FROM agentforge_api;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON app.schema_migrations FROM agentforge_driver;
GRANT SELECT ON app.schema_migrations TO agentforge_api, agentforge_driver;

-- Alembic version: services may SELECT for readiness; only migrator writes
REVOKE ALL ON TABLE app.alembic_version FROM agentforge_api, agentforge_driver, agentforge_worker;
GRANT SELECT ON TABLE app.alembic_version TO agentforge_api, agentforge_driver;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.alembic_version TO agentforge_migrator;

-- Worker must not write app business state
REVOKE ALL ON ALL TABLES IN SCHEMA app FROM agentforge_worker;

COMMIT;
