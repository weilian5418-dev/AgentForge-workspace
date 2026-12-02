"""Short-transaction persistence helpers for retrieval operations (D14-02 / R08)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update

from agentforge.driver.binding import sha256_hex
from agentforge.storage.models import RetrievalGenerationRow, RetrievalOperationRow


class RetrievalRepositoryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def request_index(
    session: Any,
    *,
    project_id: str,
    source_id: str,
    operation_kind: str,
    request_key: str,
    request_payload: dict[str, Any],
    extractor_profile_hash: str | None = None,
    parser_profile_hash: str | None = None,
    index_policy_hash: str | None = None,
) -> RetrievalOperationRow:
    request_hash = sha256_hex(request_payload)
    existing = session.scalars(
        select(RetrievalOperationRow).where(RetrievalOperationRow.request_key == request_key)
    ).one_or_none()
    if existing is not None:
        if existing.request_hash != request_hash:
            raise RetrievalRepositoryError(
                "request_key_conflict",
                "same request_key with different canonical request hash",
            )
        return existing  # type: ignore[no-any-return]

    row = RetrievalOperationRow(
        id=f"rop_{uuid4().hex}",
        source_id=source_id,
        project_id=project_id,
        operation_kind=operation_kind,
        request_key=request_key,
        request_hash=request_hash,
        extractor_profile_hash=extractor_profile_hash,
        parser_profile_hash=parser_profile_hash,
        index_policy_hash=index_policy_hash,
        status="accepted",
    )
    session.add(row)
    return row


def claim_operation(
    session: Any,
    *,
    operation_id: str,
    claim_token: str,
) -> RetrievalOperationRow:
    """Atomic CAS claim: only one worker can move accepted → dispatching (R08)."""
    now = datetime.now(UTC)
    result = session.execute(
        update(RetrievalOperationRow)
        .where(RetrievalOperationRow.id == operation_id)
        .where(RetrievalOperationRow.status == "accepted")
        .where(
            (RetrievalOperationRow.claim_token.is_(None))
            | (RetrievalOperationRow.claim_token == "")
            | (RetrievalOperationRow.claim_token == claim_token)
        )
        .values(
            claim_token=claim_token,
            status="dispatching",
            dispatch_started_at=now,
            updated_at=now,
        )
    )
    if int(getattr(result, "rowcount", 0) or 0) != 1:
        row = session.get(RetrievalOperationRow, operation_id)
        if row is None:
            raise RetrievalRepositoryError("operation_not_found", operation_id)
        if row.status in {"succeeded", "failed", "canceled"}:
            raise RetrievalRepositoryError("operation_terminal", f"status={row.status}")
        if row.claim_token and row.claim_token != claim_token:
            raise RetrievalRepositoryError("claim_held", "operation claimed by another worker")
        # Same token reclaim / non-SQL session stubs: fall back to in-memory assign.
        if row.status == "accepted" or row.claim_token == claim_token:
            row.claim_token = claim_token
            row.status = "dispatching"
            row.dispatch_started_at = now
            row.updated_at = now
            return row  # type: ignore[no-any-return]
        raise RetrievalRepositoryError("claim_failed", f"status={row.status}")

    row = session.get(RetrievalOperationRow, operation_id)
    if row is None:
        raise RetrievalRepositoryError("operation_not_found", operation_id)
    return row  # type: ignore[no-any-return]


def assert_claim_held(
    session: Any,
    *,
    operation_id: str,
    claim_token: str,
) -> RetrievalOperationRow:
    row = session.get(RetrievalOperationRow, operation_id)
    if row is None:
        raise RetrievalRepositoryError("operation_not_found", operation_id)
    if row.claim_token != claim_token:
        raise RetrievalRepositoryError("claim_mismatch", "claim token no longer held")
    if row.status not in {"dispatching", "prepared"}:
        raise RetrievalRepositoryError("operation_not_claimable", f"status={row.status}")
    return row  # type: ignore[no-any-return]


def commit_generation(
    session: Any,
    *,
    operation_id: str,
    claim_token: str,
    source_manifest_hash: str,
    extractor_profile_hash: str,
    parser_profile_hash: str,
    index_policy_hash: str,
    status: str = "ready",
    coverage_ref: str | None = None,
    materialization_ref: str | None = None,
) -> RetrievalGenerationRow:
    op = assert_claim_held(session, operation_id=operation_id, claim_token=claim_token)

    generation = RetrievalGenerationRow(
        id=f"rgn_{uuid4().hex}",
        source_id=op.source_id,
        source_manifest_hash=source_manifest_hash,
        extractor_profile_hash=extractor_profile_hash,
        parser_profile_hash=parser_profile_hash,
        index_policy_hash=index_policy_hash,
        status=status,
        coverage_ref=coverage_ref,
        materialization_ref=materialization_ref,
        completed_at=datetime.now(UTC) if status == "ready" else None,
    )
    session.add(generation)
    op.result_generation_id = generation.id
    op.status = "succeeded" if status == "ready" else "failed"
    op.updated_at = datetime.now(UTC)
    return generation
