"""Fenced builtin checkpoint access — separate from outer Run fence (D17-10)."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.orm import Session

from agentforge.builtin.leases import BuiltinLeaseError, SessionFence, assert_session_fence


class BuiltinCheckpointError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class FencedBuiltinCheckpointSaver:
    """In-process saver that re-checks session fence around put/put_writes.

    Production should proxy through a CheckpointService with graph-schema grants.
    This wrapper establishes the fence contract without pickle/arbitrary import.
    """

    def __init__(
        self,
        session: Session,
        fence: SessionFence,
        *,
        delegate: Any | None = None,
    ) -> None:
        self.session = session
        self.fence = fence
        self.delegate = delegate or InMemorySaver()

    def get_tuple(self, config: RunnableConfig) -> Any:
        self._assert_thread(config)
        return self.delegate.get_tuple(config)

    def list(self, config: RunnableConfig | None, **kwargs: Any) -> Any:
        if config is not None:
            self._assert_thread(config)
        return self.delegate.list(config, **kwargs)

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Any,
        metadata: Any,
        new_versions: Any,
    ) -> RunnableConfig:
        self._assert_thread(config)
        assert_session_fence(self.session, self.fence)
        # Reject pickle-ish metadata payloads.
        _reject_unsafe_metadata(metadata)
        result = self.delegate.put(config, checkpoint, metadata, new_versions)
        assert_session_fence(self.session, self.fence)
        return result

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Any,
        task_id: str,
        task_path: str = "",
    ) -> None:
        self._assert_thread(config)
        assert_session_fence(self.session, self.fence)
        self.delegate.put_writes(config, writes, task_id, task_path)
        assert_session_fence(self.session, self.fence)

    def get_next_version(self, current: str | None, channel: None) -> str:
        return self.delegate.get_next_version(current, channel)

    def _assert_thread(self, config: RunnableConfig) -> None:
        thread_id = (config.get("configurable") or {}).get("thread_id")
        expected = f"builtin:{self.fence.session_id}"
        if not isinstance(thread_id, str) or not thread_id.startswith(expected):
            raise BuiltinCheckpointError(
                "THREAD_MISMATCH",
                "checkpoint thread_id is not bound to this builtin session",
            )


def thread_id_for_session(*, session_id: str, attempt_id: str | None, generation: int) -> str:
    att = attempt_id or "none"
    return f"builtin:{session_id}:att:{att}:gen:{generation}"


def recover_step_result(
    *,
    session: Session,
    session_id: str,
    logical_step_id: str,
    instance_attempt_id: str | None = None,
) -> dict[str, Any] | None:
    """Prefer durable step ledger over replaying side effects."""
    from sqlalchemy import select

    from agentforge.storage.models import BuiltinStepRow

    q = select(BuiltinStepRow).where(
        BuiltinStepRow.session_id == session_id,
        BuiltinStepRow.logical_step_id == logical_step_id,
    )
    if instance_attempt_id is None:
        q = q.where(BuiltinStepRow.instance_attempt_id.is_(None))
    else:
        q = q.where(BuiltinStepRow.instance_attempt_id == instance_attempt_id)
    row = session.scalar(q)
    if row is None:
        return None
    return {
        "stepId": row.id,
        "status": row.status,
        "modelCallId": row.model_call_id,
        "toolOperationRef": row.tool_operation_ref,
        "resultObjectRef": row.result_object_ref,
        "errorCode": row.error_code,
    }


def _reject_unsafe_metadata(metadata: Any) -> None:
    if metadata is None:
        return
    if isinstance(metadata, dict):
        blob = json.dumps(metadata, default=str)
    else:
        blob = str(metadata)
    lowered = blob.lower()
    if "pickle" in lowered or "__class__" in lowered or "builtins.eval" in lowered:
        raise BuiltinCheckpointError(
            "UNSAFE_CHECKPOINT_METADATA",
            "checkpoint metadata rejected",
        )


def put_checkpoint_fenced(
    saver: FencedBuiltinCheckpointSaver,
    *,
    config: RunnableConfig,
    checkpoint: Any,
    metadata: Any,
    new_versions: Any,
) -> RunnableConfig:
    try:
        return saver.put(config, checkpoint, metadata, new_versions)
    except BuiltinLeaseError as exc:
        raise BuiltinCheckpointError(exc.code, exc.message) from exc


def put_pending_writes_fenced(
    saver: FencedBuiltinCheckpointSaver,
    *,
    config: RunnableConfig,
    writes: Any,
    task_id: str,
) -> None:
    try:
        saver.put_writes(config, writes, task_id)
    except BuiltinLeaseError as exc:
        raise BuiltinCheckpointError(exc.code, exc.message) from exc
