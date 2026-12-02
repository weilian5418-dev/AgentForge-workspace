"""Bounded builtin worker slice — no app DML / model keys in worker identity (D17-16)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from agentforge.builtin.checkpoints import FencedBuiltinCheckpointSaver, thread_id_for_session
from agentforge.builtin.graph_factory import (
    build_executor_graph,
    resolve_runtime_context,
    run_one_slice,
)
from agentforge.builtin.inbox import apply_message_at_boundary, claim_inbox_batch
from agentforge.builtin.leases import BuiltinLeaseError, claim_session_slice, release_session_lease
from agentforge.builtin.limits import ExecutionLimits, LimitCounters, check_execution_limits
from agentforge.builtin.model_bridge import GatewayChatModel
from agentforge.builtin.repository import BuiltinRepository
from agentforge.builtin.tool_broker import make_broker_from_context
from agentforge.core.config import Settings
from agentforge.storage.models import BuiltinSessionRow


class BuiltinWorkerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def probe_builtin_worker(settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or Settings()
    enabled = bool(cfg.builtin_executor_enabled)
    return {
        "component": "builtin_worker",
        "featureEnabled": enabled,
        "status": "ready" if enabled else "disabled",
        "detail": "feature flag only; process liveness is probed separately",
    }


def wake_builtin_session(
    session: Session,
    *,
    session_id: str,
    epoch: int | None = None,
) -> dict[str, Any]:
    """Enqueue-side wake helper — payload must only carry refs."""
    row = session.get(BuiltinSessionRow, session_id)
    if row is None:
        return {"status": "failed", "detail": "session missing"}
    if epoch is not None and row.worker_epoch != epoch:
        return {"status": "failed", "detail": "stale epoch wake ignored"}
    BuiltinRepository(session).append_session_event(
        session_id=session_id,
        event_type="session.wake",
        payload={"epoch": row.worker_epoch},
    )
    session.flush()
    return {
        "status": "accepted",
        "sessionId": session_id,
        "epoch": row.worker_epoch,
        "intent": "builtin.session.wake.v1",
    }


def run_builtin_slice(
    session: Session,
    *,
    session_id: str,
    owner: str,
    gateway_model: GatewayChatModel | None = None,
    workspace_root: str | None = None,
    principal: str = "builtin_worker",
    messages: list[Any] | None = None,
    limits: ExecutionLimits | None = None,
) -> dict[str, Any]:
    """Run one bounded slice under a session lease, then release.

    Control process supplies GatewayChatModel; worker code paths must not
    construct provider clients with secrets.
    """
    settings = Settings()
    if not settings.builtin_executor_enabled:
        return {"status": "blocked", "detail": "builtin_executor_enabled=false"}

    row = session.get(BuiltinSessionRow, session_id)
    if row is None:
        raise BuiltinWorkerError("SESSION_NOT_FOUND", "builtin session missing")
    if row.status in {"closed", "stopped"}:
        return {"status": "skipped", "detail": f"session_{row.status}"}
    if row.control_request and str(row.control_request).startswith("stop:"):
        return {"status": "skipped", "detail": "stop_requested"}

    try:
        fence = claim_session_slice(session, session_id=session_id, owner=owner)
    except BuiltinLeaseError as exc:
        return {"status": "blocked", "detail": exc.message, "errorCode": exc.code}

    repo = BuiltinRepository(session)
    counters = LimitCounters()
    lim = limits or ExecutionLimits()
    try:
        # Safe boundary: consume a small inbox batch before model/tools.
        for item in claim_inbox_batch(repo, session_id=session_id, limit=4):
            apply_message_at_boundary(
                repo, session_id=session_id, inbox_id=item["inboxId"], source="platform"
            )

        limit_hit = check_execution_limits(counters, lim)
        if limit_hit:
            return {"status": "blocked", "detail": limit_hit, "fence": fence.__dict__}

        if gateway_model is None or workspace_root is None:
            # Slice without model still useful for inbox/stop processing.
            return {
                "status": "succeeded",
                "detail": "inbox_boundary_only",
                "sessionId": session_id,
                "epoch": fence.epoch,
            }

        broker = make_broker_from_context(
            session,
            repo=repo,
            session_id=session_id,
            workspace_id=row.workspace_id,
            workspace_root=workspace_root,
            principal=principal,
            run_id=row.run_id,
            role_id=None,
            instance_id=row.instance_id,
            attempt_id=row.instance_attempt_id,
            generation=row.execution_generation,
            session_ref=row.session_ref,
        )
        saver = FencedBuiltinCheckpointSaver(session, fence)
        graph = build_executor_graph(
            model=gateway_model,
            broker_invoke=broker.invoke,
            checkpointer=saver,
            limits=lim,
            counters=counters,
        )
        thread_id = thread_id_for_session(
            session_id=session_id,
            attempt_id=row.instance_attempt_id,
            generation=row.execution_generation,
        )
        ctx = resolve_runtime_context(
            session_id=session_id,
            session_ref=row.session_ref,
            toolset_version=row.toolset_version,
        )
        state = {**ctx, "messages": list(messages or [])}
        config = {"configurable": {"thread_id": thread_id}}
        result = run_one_slice(graph, config=config, state=state)
        repo.append_session_event(
            session_id=session_id,
            event_type="session.slice.completed",
            payload={"epoch": fence.epoch, "modelCalls": counters.model_calls},
        )
        session.flush()
        return {
            "status": "succeeded",
            "sessionId": session_id,
            "epoch": fence.epoch,
            "modelCalls": counters.model_calls,
            "toolSteps": counters.tool_steps,
            "resultKeys": list(result.keys()) if isinstance(result, dict) else [],
        }
    finally:
        try:
            release_session_lease(session, fence)
        except BuiltinLeaseError:
            pass


def run_builtin_slice_from_settings(
    engine: Engine,
    settings: Settings,
    *,
    payload: dict[str, Any],
) -> str:
    """Queue handler entry — payload only has session/step/epoch refs."""
    from agentforge.storage.uow import unit_of_work_connection

    session_id = str(payload.get("sessionId") or "")
    owner = str(payload.get("owner") or "builtin_worker")
    if not session_id:
        raise ValueError("builtin slice requires sessionId")
    if not settings.builtin_executor_enabled:
        return "blocked"
    with unit_of_work_connection(engine) as uow:
        out = run_builtin_slice(uow.session, session_id=session_id, owner=owner)
        return str(out.get("status") or "unknown")


def handle_builtin_queue_intent(
    engine: Engine,
    settings: Settings,
    *,
    intent_type: str,
    payload: dict[str, Any],
) -> str:
    from agentforge.queue.constants import (
        INTENT_BUILTIN_SESSION_STEP,
        INTENT_BUILTIN_SESSION_STOP,
        INTENT_BUILTIN_SESSION_WAKE,
    )
    from agentforge.storage.uow import unit_of_work_connection

    if not settings.builtin_executor_enabled:
        return "blocked"
    session_id = str(payload.get("sessionId") or "")
    if not session_id:
        raise ValueError(f"{intent_type} requires sessionId")
    if intent_type == INTENT_BUILTIN_SESSION_STEP:
        return run_builtin_slice_from_settings(engine, settings, payload=payload)
    if intent_type == INTENT_BUILTIN_SESSION_WAKE:
        with unit_of_work_connection(engine) as uow:
            epoch = payload.get("epoch")
            out = wake_builtin_session(
                uow.session,
                session_id=session_id,
                epoch=int(epoch) if epoch is not None else None,
            )
            return str(out.get("status") or "unknown")
    if intent_type == INTENT_BUILTIN_SESSION_STOP:
        from agentforge.builtin.stop_coordinator import confirm_quiescence, request_builtin_stop

        with unit_of_work_connection(engine) as uow:
            op_id = str(payload.get("operationId") or f"stop_{session_id}")
            request_builtin_stop(uow.session, session_id=session_id, operation_id=op_id)
            out = confirm_quiescence(uow.session, session_id=session_id)
            return str(out.get("status") or "unknown")
    raise ValueError(f"Unsupported builtin intent: {intent_type}")
