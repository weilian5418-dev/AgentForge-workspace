"""Durable builtin inbox receive — receipt ≠ task completion (D17-06/11)."""

from __future__ import annotations

from typing import Any

from agentforge.builtin.repository import BuiltinRepository, BuiltinRepositoryError


def _nested_payload(envelope: dict[str, Any]) -> dict[str, Any]:
    """D09 envelopes nest body under payload/context — do not only read top-level text."""
    if not isinstance(envelope, dict):
        return {}
    for key in ("payload", "context", "body", "message"):
        nested = envelope.get(key)
        if isinstance(nested, dict):
            return nested
    return envelope


def _message_type(envelope: dict[str, Any]) -> str:
    for key in ("messageType", "message_type", "type", "kind"):
        value = envelope.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    nested = _nested_payload(envelope)
    for key in ("messageType", "message_type", "type", "kind"):
        value = nested.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "task.assignment"


def _delivery_id(envelope: dict[str, Any]) -> str:
    for key in ("deliveryId", "delivery_id", "idempotencyKey", "idempotency_key"):
        value = envelope.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    nested = _nested_payload(envelope)
    for key in ("deliveryId", "delivery_id"):
        value = nested.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    msg_id = envelope.get("messageId") or envelope.get("message_id") or nested.get("messageId")
    if isinstance(msg_id, str) and msg_id.strip():
        return f"del_from_msg_{msg_id.strip()}"
    raise BuiltinRepositoryError("MISSING_DELIVERY_ID", "payload lacks deliveryId")


def _message_id(envelope: dict[str, Any]) -> str | None:
    for key in ("messageId", "message_id", "id"):
        value = envelope.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    nested = _nested_payload(envelope)
    value = nested.get("messageId") or nested.get("message_id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def enqueue_received_task(
    repo: BuiltinRepository, *, session_ref: str, payload: dict[str, Any]
) -> dict[str, Any]:
    view = repo.get_current_session(session_ref=session_ref)
    if view is None:
        return {"status": "failed", "detail": "unknown sessionRef"}
    try:
        delivery_id = _delivery_id(payload)
    except BuiltinRepositoryError as exc:
        return {"status": "failed", "detail": exc.message, "errorCode": exc.code}
    message_type = _message_type(payload)
    if message_type != "task.assignment":
        # Still durable-receive unknown typed messages into inbox; do not start work.
        pass
    try:
        receipt = repo.append_inbox_receipt(
            session_id=view.session_id,
            delivery_id=delivery_id,
            message_type=message_type,
            message_id=_message_id(payload),
            payload_ref=None,
        )
    except BuiltinRepositoryError as exc:
        return {"status": "failed", "detail": exc.message, "errorCode": exc.code}
    # Persist a step intent to schedule work — does not run the model here.
    if message_type == "task.assignment":
        repo.insert_step_idempotently(
            session_id=view.session_id,
            logical_step_id=f"recv_{delivery_id}",
            kind="model",
            request_hash=_stable_hash({"deliveryId": delivery_id, "type": message_type}),
            instance_attempt_id=view.instance_attempt_id,
            status="prepared",
        )
        row = repo.get_session_by_id(view.session_id)
        if row is not None and row.status in {"created", "active"}:
            row.status = "active"
    return {
        "status": "received",
        "receiptRef": receipt.receipt_ref,
        "sessionRef": session_ref,
        "deliveryId": delivery_id,
        "messageType": message_type,
        "detail": "durable_receive_only",
    }


def enqueue_received_message(
    repo: BuiltinRepository, *, session_ref: str, message: dict[str, Any]
) -> dict[str, Any]:
    view = repo.get_current_session(session_ref=session_ref)
    if view is None:
        return {"status": "failed", "detail": "unknown sessionRef"}
    try:
        delivery_id = _delivery_id(message)
    except BuiltinRepositoryError as exc:
        return {"status": "failed", "detail": exc.message, "errorCode": exc.code}
    message_type = _message_type(message)
    try:
        receipt = repo.append_inbox_receipt(
            session_id=view.session_id,
            delivery_id=delivery_id,
            message_type=message_type,
            message_id=_message_id(message),
        )
    except BuiltinRepositoryError as exc:
        return {"status": "failed", "detail": exc.message, "errorCode": exc.code}
    return {
        "status": "received",
        "receiptRef": receipt.receipt_ref,
        "sessionRef": session_ref,
        "deliveryId": delivery_id,
        "messageType": message_type,
        "detail": "durable_message_receive",
    }


def _stable_hash(payload: dict[str, Any]) -> str:
    import hashlib
    import json

    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


_TRUSTED_RELEASE_SOURCES = frozenset({"platform", "stage_service", "driver"})
_FORBIDDEN_SELF_ELEVATION = frozenset(
    {"stage.release", "fact.stopped", "fact.released", "permission.grant"}
)


def claim_inbox_batch(
    repo: BuiltinRepository, *, session_id: str, limit: int = 8
) -> list[dict[str, Any]]:
    """Claim received/queued inbox rows at a safe boundary (not mid-write)."""
    from datetime import UTC, datetime

    from sqlalchemy import select

    from agentforge.storage.models import BuiltinInboxRow

    rows = list(
        repo.session.scalars(
            select(BuiltinInboxRow)
            .where(
                BuiltinInboxRow.session_id == session_id,
                BuiltinInboxRow.status.in_(("received", "queued")),
            )
            .order_by(BuiltinInboxRow.created_at)
            .limit(limit)
        ).all()
    )
    claimed: list[dict[str, Any]] = []
    for row in rows:
        row.status = "queued"
        claimed.append(
            {
                "inboxId": row.id,
                "deliveryId": row.delivery_id,
                "messageType": row.message_type,
                "messageId": row.message_id,
                "receiptRef": row.receipt_ref,
                "payloadRef": row.payload_ref,
            }
        )
    if claimed:
        repo.session.flush()
        _ = datetime.now(UTC)
    return claimed


def apply_message_at_boundary(
    repo: BuiltinRepository,
    *,
    session_id: str,
    inbox_id: str,
    source: str = "platform",
    current_schema_version: str | None = None,
) -> dict[str, Any]:
    """Consume one inbox message at a loop safety boundary.

    Fake approvals / stage.release from the model are rejected.
    """
    from datetime import UTC, datetime

    from agentforge.storage.models import BuiltinInboxRow, BuiltinSessionRow

    row = repo.session.get(BuiltinInboxRow, inbox_id)
    if row is None or row.session_id != session_id:
        return {"status": "failed", "detail": "inbox entry not found for session"}
    if row.status == "consumed":
        return {
            "status": "succeeded",
            "detail": "already_consumed",
            "receiptRef": row.receipt_ref,
        }

    message_type = row.message_type
    if message_type in _FORBIDDEN_SELF_ELEVATION and source not in _TRUSTED_RELEASE_SOURCES:
        row.status = "rejected"
        repo.session.flush()
        return {
            "status": "rejected",
            "detail": "untrusted_elevation_message",
            "messageType": message_type,
        }
    if message_type == "stage.release" and source not in _TRUSTED_RELEASE_SOURCES:
        row.status = "rejected"
        repo.session.flush()
        return {"status": "rejected", "detail": "stage.release requires trusted platform source"}

    session_row = repo.session.get(BuiltinSessionRow, session_id)
    if session_row is not None and session_row.status == "quiescing":
        # Allow stop/finish related messages only.
        if message_type not in {
            "task.assignment",
            "review.feedback",
            "task.rework",
            "clarification.request",
        }:
            return {
                "status": "deferred",
                "detail": "session_quiescing",
                "messageType": message_type,
            }

    row.status = "consumed"
    row.consumed_at = datetime.now(UTC)
    repo.append_session_event(
        session_id=session_id,
        event_type="inbox.consumed",
        payload={
            "inboxId": inbox_id,
            "messageType": message_type,
            "deliveryId": row.delivery_id,
            "schemaVersion": current_schema_version,
        },
    )
    repo.session.flush()
    return {
        "status": "succeeded",
        "messageType": message_type,
        "deliveryId": row.delivery_id,
        "receiptRef": row.receipt_ref,
        "action": _message_action(message_type),
    }


def emit_bound_reply(
    repo: BuiltinRepository,
    *,
    session_id: str,
    request_id: str,
    reply_type: str,
    summary: str,
) -> dict[str, Any]:
    """Record a typed outbound reply bound to a requestId (not free-form elevation)."""
    event_id = repo.append_session_event(
        session_id=session_id,
        event_type="message.reply",
        payload={
            "requestId": request_id,
            "replyType": reply_type,
            "summary": summary[:512],
        },
    )
    return {"status": "succeeded", "eventId": event_id, "requestId": request_id}


def _message_action(message_type: str) -> str:
    return {
        "task.assignment": "start_or_bind_work_package",
        "clarification.request": "await_clarification_reply",
        "contract.change_request": "plan_change_suggestion_only",
        "task.rework": "bind_rework_order",
        "review.feedback": "apply_review_feedback",
        "stage.release": "consume_platform_release_fact",
    }.get(message_type, "record_only")
