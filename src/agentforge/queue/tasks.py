"""Procrastinate task definitions (Blueprint — bound by queue app)."""

from __future__ import annotations

from typing import Any

from procrastinate import Blueprint, RetryStrategy

from agentforge.queue.constants import (
    CONTROL_QUEUE_NAME,
    DEFAULT_QUEUE_NAME,
    DRIVER_QUEUE_NAME,
    TASK_MODEL_PROBE,
)

blueprint = Blueprint()


@blueprint.task(
    name="agentforge.execute_model_operation",
    queue=DEFAULT_QUEUE_NAME,
    pass_context=False,
)
def execute_model_operation(
    operation_id: str,
    outbox_id: str | None = None,
    task_type: str = TASK_MODEL_PROBE,
    task_version: int = 1,
    provider_config_version: int | None = None,
) -> str:
    from agentforge.core.config import Settings
    from agentforge.queue.executor import execute_operation

    return execute_operation(
        Settings(),
        operation_id=operation_id,
        outbox_id=outbox_id,
        task_type=task_type,
        task_version=task_version,
        provider_config_version=provider_config_version,
    )


@blueprint.task(name="agentforge.forward_approval", queue=DEFAULT_QUEUE_NAME, pass_context=False)
def forward_approval(approval_id: str, operation_id: str, task_version: int = 1) -> str:
    from agentforge.core.config import Settings
    from agentforge.permissions.service import process_pending_forward
    from agentforge.storage.database import create_database_engine

    if task_version != 1 or not operation_id:
        raise ValueError("Invalid approval dispatch version or operationId")
    engine = create_database_engine(Settings())
    if engine is None:
        raise RuntimeError("Database is not configured")
    try:
        return process_pending_forward(engine, approval_id, operation_id=operation_id).status
    finally:
        engine.dispose()


@blueprint.task(
    name="agentforge.collaboration_operation",
    queue=CONTROL_QUEUE_NAME,
    pass_context=False,
    retry=RetryStrategy(max_attempts=3, wait=2),
)
def collaboration_operation(
    intent_type: str, payload: dict[str, Any], task_version: int = 1
) -> str:
    from agentforge.artifacts.store import ArtifactStore
    from agentforge.core.config import Settings
    from agentforge.instances.worker import process_delivery, process_instance_operation
    from agentforge.stages.service import StageService
    from agentforge.stages.worker import process_submission
    from agentforge.storage.database import create_database_engine
    from agentforge.storage.uow import unit_of_work_connection

    if task_version != 1:
        raise ValueError("Unsupported task version")
    settings = Settings()
    engine = create_database_engine(settings)
    if engine is None:
        raise ValueError("Database not configured")
    from agentforge.queue.control_identity import require_control_role

    try:
        require_control_role(engine)
        if intent_type == "integration_build":
            from agentforge.integration.coordinator import process_integration_build

            result = process_integration_build(engine, settings, build_id=payload["buildId"])
            return result.status
        if intent_type == "integration_check":
            from agentforge.integration.check_worker import process_check_run

            process_check_run(engine, settings, check_run_id=payload["checkRunId"])
            from agentforge.integration.orchestration import advance_integration

            return advance_integration(engine, settings, cycle_id=payload["cycleId"])
        if intent_type == "integration.evaluate":
            from agentforge.integration.orchestration import advance_integration

            return advance_integration(engine, settings, cycle_id=payload["cycleId"])
        if intent_type == "delivery.manifest_build":
            from agentforge.delivery.manifest import build_and_publish_manifest

            build_and_publish_manifest(
                engine,
                ArtifactStore(settings.state_dir / "artifact_store"),
                version_id=payload["versionId"],
                cycle_id=payload["cycleId"],
            )
            return "published"
        if intent_type in {"recovery.apply", "rework.prepare"}:
            from agentforge.recovery.coordinator import process_transition

            return process_transition(
                engine,
                settings,
                case_id=payload.get("caseId"),
                rework_order_id=payload.get("reworkOrderId"),
            )
        if intent_type.startswith("instance."):
            return str(process_instance_operation(engine, payload["operationId"])["status"])
        if intent_type == "message.deliver":
            return str(process_delivery(engine, payload["deliveryId"])["status"])
        if intent_type == "stage.stop_verify":
            from agentforge.stages.errors import StageError
            from agentforge.storage.models import StageRow, StageSubmissionRow

            try:
                result = process_submission(engine, settings, payload["submissionId"])
                return str(result["status"])
            except StageError as exc:
                with unit_of_work_connection(engine) as uow:
                    sub = uow.session.get(StageSubmissionRow, payload["submissionId"])
                    stage = uow.session.get(StageRow, sub.stage_id) if sub else None
                    if stage and exc.code != "submission_incomplete":
                        stage.status = "blocked"
                        stage.waiting_reason = "awaiting_stop_verification"
                raise
        if intent_type == "stage.evaluate":
            with unit_of_work_connection(engine) as uow:
                result = StageService(
                    uow.session, store=ArtifactStore(settings.state_dir / "artifact_store")
                ).apply_evaluation(payload["stageId"])
                return str(result.get("status", "released"))
        if intent_type == "stage.released":
            return "release_recorded"  # D11 consumes readiness, never bypasses eligibility.
        if intent_type == "workspace.prepare":
            from agentforge.driver.workspace_preparation import process_workspace_preparation

            return str(process_workspace_preparation(engine, payload, settings=settings)["status"])
        if intent_type == "recovery.inspect":
            from agentforge.recovery.probe import probe_case

            case_id = str(payload.get("caseId") or "")
            if not case_id:
                raise ValueError("recovery.inspect requires caseId")
            return str(probe_case(engine, settings, case_id)["status"])
        from agentforge.queue.constants import BUILTIN_INTENTS, MCP_INTENTS, RETRIEVAL_INTENTS

        if intent_type in RETRIEVAL_INTENTS:
            from agentforge.retrieval.worker import process_retrieval_intent

            return process_retrieval_intent(
                engine, settings, intent_type=intent_type, payload=payload
            )
        if intent_type in MCP_INTENTS:
            from agentforge.tooling.worker import run_mcp_operation_from_settings

            return run_mcp_operation_from_settings(engine, settings, payload=payload)
        if intent_type in BUILTIN_INTENTS:
            from agentforge.builtin.worker import handle_builtin_queue_intent

            return handle_builtin_queue_intent(
                engine, settings, intent_type=intent_type, payload=payload
            )
        raise ValueError("Unsupported collaboration intent")
    finally:
        engine.dispose()


@blueprint.task(
    name="agentforge.driver_step",
    queue=DRIVER_QUEUE_NAME,
    pass_context=False,
    retry=RetryStrategy(max_attempts=3, wait=2),
)
def driver_step(run_id: str, wake_signal_id: str | None = None, task_version: int = 1) -> str:
    """Bounded Driver fragment via drive_once (D11.8)."""
    from agentforge.core.config import Settings
    from agentforge.driver.fencing import DriverFenceLost
    from agentforge.driver.service import drive_once
    from agentforge.queue.control_identity import require_control_role
    from agentforge.storage.database import create_database_engine

    if task_version != 1:
        raise ValueError("Unsupported task version")
    if not run_id:
        raise ValueError("driver_step requires run_id")
    settings = Settings()
    engine = create_database_engine(settings)
    if engine is None:
        raise ValueError("Database not configured")
    try:
        require_control_role(engine)
        result = drive_once(
            settings,
            run_id=run_id,
            wake_signal_id=wake_signal_id,
            owner=f"driver_step:{wake_signal_id or 'none'}",
            engine=engine,
        )
        return f"{result.outcome}:{result.thread_id or '-'}"
    except DriverFenceLost as exc:
        return f"fence_lost:{exc.message}"
    finally:
        engine.dispose()
