"""DrainReport provider registry (D19-06)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from sqlalchemy import func, literal, or_, select, text
from sqlalchemy.orm import Session

from agentforge.core.config import Settings
from agentforge.runtime.drain import DrainVerification, collect_drain_report
from agentforge.storage.models import (
    AsyncOperationRow,
    BuiltinSessionLeaseRow,
    BuiltinSessionRow,
    BuiltinStepRow,
    DocumentOperationRow,
    McpAttemptRow,
    McpConnectionLeaseRow,
    McpOperationRow,
    ModelCallRow,
    Outbox,
    RunLease,
    RunWakeSignalRow,
    SchedulerOperationRow,
)

ProviderFn = Callable[..., dict[str, Any]]
DrainKind = Literal[
    "collaboration",
    "model",
    "runner",
    "mcp",
    "builtin",
    "render",
    "publish",
    "gc",
    "backup",
    "graph",
    "queue",
]


def _empty_provider(
    *,
    name: str,
    verification: DrainVerification = "unknown",
    detail: str,
) -> dict[str, Any]:
    return {
        "provider": name,
        "verification": verification,
        "pending": [],
        "unknown": [] if verification == "verified_empty" else [{"reason": detail}],
        "detail": detail,
    }


def _collaboration_provider(session: Session) -> dict[str, Any]:
    report = collect_drain_report(session)
    verification: DrainVerification = report["verification"]
    return {
        "provider": "collaboration",
        "verification": verification,
        "pending": report.get("pendingAgentInstances", []),
        "unknown": report.get("unknownOperations", []),
        "unconfirmed": report.get("unconfirmedSideEffects", []),
        "detail": report.get("message"),
    }


def _table_presence_provider(
    session: Session, *, name: str, schema: str, table: str
) -> dict[str, Any]:
    from sqlalchemy import text

    exists = (
        session.connection()
        .execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = :schema AND table_name = :table"
            ),
            {"schema": schema, "table": table},
        )
        .scalar()
    )
    if not exists:
        return _empty_provider(
            name=name,
            verification="unknown",
            detail=f"table {schema}.{table} missing — not treated as empty",
        )
    # Presence alone is not verified_empty; require a dedicated resolver.
    return _empty_provider(
        name=name,
        verification="unknown",
        detail=f"{name} resolver not fully implemented — unknown until probed",
    )


def _model_provider(session: Session) -> dict[str, Any]:
    return _query_provider(
        session,
        name="model",
        queries=[
            (
                ModelCallRow,
                or_(
                    ModelCallRow.status.not_in(("succeeded", "failed", "blocked", "canceled")),
                    ModelCallRow.settlement_status.not_in(("none", "settled", "released")),
                ),
            )
        ],
    )


def _query_provider(
    session: Session, *, name: str, queries: list[tuple[Any, Any]]
) -> dict[str, Any]:
    pending: list[dict[str, Any]] = []
    truncated = False
    for model, condition in queries:
        # An expired lease or an unfamiliar status cannot prove the writer stopped.
        identity = getattr(model, "id", None)
        if identity is None:
            identity = getattr(model, "session_id", None)
        if identity is None:
            identity = model.run_id
        state = getattr(model, "status", None)
        if state is None:
            state = getattr(model, "delivery_status", literal("open"))
        assert identity is not None and state is not None
        rows = (
            session.execute(
                select(identity.label("operationId"), state.label("status"))
                .where(condition)
                .limit(501)
            )
            .mappings()
            .all()
        )
        truncated = truncated or len(rows) >= 501
        for row in rows:
            pending.append(
                {
                    "kind": model.__tablename__,
                    "operationId": row["operationId"],
                    "status": row["status"],
                }
            )
    return {
        "provider": name,
        "verification": "pending" if pending else "verified_empty",
        "pending": pending,
        "unknown": [],
        "detail": f"{name} operation and ownership ledgers queried",
        "truncated": truncated,
    }


def _mcp_provider(session: Session) -> dict[str, Any]:
    return _query_provider(
        session,
        name="mcp",
        queries=[
            (
                McpOperationRow,
                McpOperationRow.status.not_in(("succeeded", "failed", "canceled", "rejected")),
            ),
            (McpAttemptRow, McpAttemptRow.finished_at.is_(None)),
            (
                McpConnectionLeaseRow,
                or_(
                    McpConnectionLeaseRow.closed_at.is_(None),
                    McpConnectionLeaseRow.residue_checked_at.is_(None),
                ),
            ),
        ],
    )


def _builtin_provider(session: Session) -> dict[str, Any]:
    return _query_provider(
        session,
        name="builtin",
        queries=[
            (BuiltinSessionRow, BuiltinSessionRow.status.not_in(("closed", "stopped"))),
            (
                BuiltinStepRow,
                BuiltinStepRow.status.not_in(("succeeded", "failed", "canceled", "completed")),
            ),
            (BuiltinSessionLeaseRow, BuiltinSessionLeaseRow.owner.is_not(None)),
        ],
    )


def _render_provider(session: Session) -> dict[str, Any]:
    return _query_provider(
        session,
        name="render",
        queries=[
            (
                DocumentOperationRow,
                DocumentOperationRow.status.not_in(("succeeded", "failed", "blocked", "canceled")),
            )
        ],
    )


def _graph_provider(session: Session) -> dict[str, Any]:
    return _query_provider(
        session,
        name="graph",
        queries=[
            (
                SchedulerOperationRow,
                SchedulerOperationRow.status.not_in(
                    ("succeeded", "failed", "blocked", "canceled", "obsolete")
                ),
            ),
            (RunWakeSignalRow, RunWakeSignalRow.status.not_in(("completed", "obsolete"))),
            # Expired graph leases cannot commit through the driver's DB fence.
            (RunLease, RunLease.expires_at > func.now()),
        ],
    )


def _queue_provider(session: Session) -> dict[str, Any]:
    report = _query_provider(
        session,
        name="queue",
        queries=[
            (
                AsyncOperationRow,
                AsyncOperationRow.status.not_in(("succeeded", "failed", "blocked", "canceled")),
            ),
            (Outbox, Outbox.delivery_status.not_in(("dispatched", "dead"))),
        ],
    )
    # Dispatched outbox entries can already be running in Procrastinate.
    jobs = (
        session.execute(
            text(
                "SELECT id, status FROM queue.procrastinate_jobs "
                "WHERE status NOT IN ('succeeded', 'failed', 'cancelled', 'aborted') LIMIT 501"
            )
        )
        .mappings()
        .all()
    )
    if jobs:
        report["pending"].extend(
            {"kind": "queue_job", "operationId": str(r["id"]), "status": r["status"]} for r in jobs
        )
        report["verification"] = "pending"
    return report


def _runner_provider(session: Session) -> dict[str, Any]:
    from sqlalchemy import select

    from agentforge.storage.models import RunnerOperationRow

    try:
        rows = list(
            session.scalars(
                select(RunnerOperationRow).where(
                    RunnerOperationRow.status.in_(
                        ("unknown", "issued", "running", "needs_reconciliation")
                    )
                )
            ).all()
        )
    except Exception as exc:  # noqa: BLE001
        return _empty_provider(
            name="runner",
            verification="unknown",
            detail=f"runner probe failed: {type(exc).__name__}",
        )
    if rows:
        return {
            "provider": "runner",
            "verification": "pending",
            "pending": [{"operationId": r.id, "status": r.status} for r in rows],
            "unknown": [],
            "detail": "runner operations still active or unknown",
        }
    return {
        "provider": "runner",
        "verification": "verified_empty",
        "pending": [],
        "unknown": [],
        "detail": "no active runner operations",
    }


def _stub_unknown(name: str) -> Callable[[Session], dict[str, Any]]:
    def _fn(_session: Session) -> dict[str, Any]:
        return _empty_provider(
            name=name,
            verification="unknown",
            detail=f"{name} drain provider registered but not fully resolved",
        )

    return _fn


DRAIN_PROVIDERS: dict[str, Callable[[Session], dict[str, Any]]] = {
    "collaboration": _collaboration_provider,
    "model": _model_provider,
    "runner": _runner_provider,
    "mcp": _mcp_provider,
    "builtin": _builtin_provider,
    "render": _render_provider,
    "publish": _stub_unknown("publish"),
    "gc": _stub_unknown("gc"),
    "backup": _stub_unknown("backup"),
    "graph": _graph_provider,
    "queue": _queue_provider,
}


def register_drain_provider(name: str, fn: Callable[[Session], dict[str, Any]]) -> None:
    DRAIN_PROVIDERS[name] = fn


def collect_full_drain_report(
    session: Session,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Aggregate all registered providers. unknown ≠ verified_empty."""
    _ = settings
    providers: list[dict[str, Any]] = []
    any_pending = False
    any_unknown = False
    for name, fn in DRAIN_PROVIDERS.items():
        try:
            # A missing optional table must not abort every later PostgreSQL probe.
            with session.begin_nested():
                report = fn(session)
        except Exception as exc:  # noqa: BLE001
            report = _empty_provider(
                name=name,
                verification="unknown",
                detail=f"provider error: {type(exc).__name__}",
            )
        providers.append(report)
        ver = report.get("verification")
        if ver == "pending":
            any_pending = True
        if ver == "unknown":
            any_unknown = True
        if report.get("pending") or report.get("unknown"):
            if ver != "verified_empty":
                any_unknown = any_unknown or ver == "unknown"
                any_pending = any_pending or ver == "pending"

    if any_pending:
        verification: DrainVerification = "pending"
        complete = False
    elif any_unknown:
        verification = "unknown"
        complete = False
    else:
        verification = "verified_empty"
        complete = True

    return {
        "drainComplete": complete,
        "verification": verification,
        "providers": providers,
        "message": (
            "all registered drain providers verified empty"
            if complete
            else "drain incomplete — pending or unknown providers remain"
        ),
    }


def verify_no_mutating_writers(
    session: Session,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Conservative writer check used before upgrade/backup.

    Missing resolvers → blocked, never assumed clear.
    """
    report = collect_full_drain_report(session, settings=settings)
    if report["verification"] != "verified_empty":
        return {
            "ok": False,
            "blocked": True,
            "verification": report["verification"],
            "detail": "mutating writers not confirmed clear",
            "report": report,
        }
    return {
        "ok": True,
        "blocked": False,
        "verification": "verified_empty",
        "detail": "no pending/unknown writers from registered providers",
        "report": report,
    }
