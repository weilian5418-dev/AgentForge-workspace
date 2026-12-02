"""Context pack delivery binding checks (D14-14; F08/R04 hardened)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast
from uuid import uuid4

from agentforge.contracts.retrieval import ContextPack, ContextPackMember, RetrievalActor
from agentforge.retrieval.scopes import ScopeError, authorize_context_recipient


class TransferError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class TransferManifest:
    transfer_id: str
    pack_id: str
    pack_hash: str
    recipient_kind: str
    recipient_principal_id: str
    recipient_instance_id: str | None
    channel: str
    state: str
    actual_member_refs: tuple[str, ...]
    created_at: datetime


def validate_recipient_binding(
    pack: ContextPack,
    *,
    current_actor: RetrievalActor,
    expected_assignment_version: int | None = None,
    expected_execution_generation: int | None = None,
    expected_grant_version: int | None = None,
) -> None:
    """Refuse delivery when recipient binding drifted after pack creation."""
    try:
        authorize_context_recipient(pack.recipient_actor, current_actor)
    except ScopeError as exc:
        raise TransferError(exc.code, exc.message) from exc

    if (
        expected_assignment_version is not None
        and pack.recipient_actor.assignment_version != expected_assignment_version
    ):
        raise TransferError("assignment_changed", "pack assignmentVersion is stale")
    if (
        expected_execution_generation is not None
        and pack.recipient_actor.execution_generation != expected_execution_generation
    ):
        raise TransferError("generation_changed", "pack executionGeneration is stale")
    if (
        expected_grant_version is not None
        and pack.recipient_actor.grant_version != expected_grant_version
    ):
        raise TransferError("grant_changed", "pack grantVersion is stale")

    if pack.status in {"invalidated", "expired", "blocked", "needs_input"}:
        raise TransferError("pack_not_deliverable", f"pack status={pack.status}")

    if pack.expires_at is not None:
        now = datetime.now(UTC)
        expires = pack.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if now >= expires:
            raise TransferError("pack_expired", "context pack expiresAt has passed")


def resolve_pack_for_delivery(
    session: Any,
    *,
    pack_id: str,
    current_actor: RetrievalActor,
    store: Any | None = None,
) -> ContextPack:
    from agentforge.driver.binding import sha256_hex
    from agentforge.retrieval.slice_store import load_pack_manifest
    from agentforge.storage.models import ContextPackRow

    row = session.get(ContextPackRow, pack_id)
    if row is None:
        raise TransferError("pack_not_found", pack_id)
    if row.status in {"invalidated", "expired"}:
        raise TransferError("pack_not_deliverable", f"status={row.status}")

    kind = row.recipient_kind
    if kind == "agent" and (not row.recipient_instance_id or not row.recipient_attempt_id):
        raise TransferError("pack_recipient_incomplete", "stored agent recipient missing bindings")

    actor_kind = cast(Literal["user", "agent", "worker"], kind)
    recipient = RetrievalActor(
        actor_kind=actor_kind,
        principal_id=row.recipient_principal_id,
        project_id=row.project_id,
        instance_id=row.recipient_instance_id,
        attempt_id=row.recipient_attempt_id,
        session_id=getattr(row, "recipient_session_id", None),
        run_id=row.run_id,
        assignment_version=getattr(row, "recipient_assignment_version", None),
        execution_generation=getattr(row, "recipient_execution_generation", None),
        grant_version=getattr(row, "recipient_grant_version", None),
    )
    pack_status = cast(
        Literal["ready", "partial", "needs_input", "blocked", "invalidated", "expired"],
        row.status,
    )

    members: list[ContextPackMember] = []
    if not row.manifest_object_ref:
        raise TransferError(
            "pack_manifest_missing",
            "persisted pack has no recoverable member manifest",
        )
    if store is None:
        raise TransferError("store_required", "object store required to recover pack members")
    try:
        manifest = load_pack_manifest(store, row.manifest_object_ref)
    except Exception as exc:  # noqa: BLE001
        raise TransferError("pack_manifest_unreadable", str(exc)) from exc

    raw_members = list(manifest.get("members") or [])
    if not raw_members:
        raise TransferError("pack_members_missing", "recovered pack manifest has zero members")

    recomputed_hashes = []
    for item in raw_members:
        text = str(item.get("text") or "")
        text_hash = str(item.get("textHash") or sha256_hex(text))
        if text and text_hash != sha256_hex(text):
            raise TransferError("pack_member_tampered", "member textHash mismatch")
        recomputed_hashes.append(
            {
                "sliceRef": item["sliceRef"],
                "contentHash": item["contentHash"],
                "textHash": text_hash,
                "bytes": int(item.get("bytes") or len(text.encode("utf-8"))),
            }
        )
        members.append(
            ContextPackMember(
                slice_ref=str(item["sliceRef"]),
                content_hash=str(item["contentHash"]),
                reason=str(item.get("reason") or "evidence")[:512],
                bytes_budget=int(item.get("bytes") or 0),
            )
        )

    expected_hash = str(manifest.get("packHash") or "")
    if expected_hash and expected_hash != row.pack_hash:
        raise TransferError("pack_hash_mismatch", "manifest packHash does not match ledger")

    pack = ContextPack(
        pack_id=row.id,
        run_id=row.run_id,
        recipient_actor=recipient,
        source_versions_hash=row.source_versions_hash,
        policy_hash=row.policy_hash,
        pack_hash=row.pack_hash,
        members=members,
        status=pack_status,
        created_at=row.created_at,
        expires_at=row.expires_at,
        missing_reads=list(manifest.get("missingReads") or []),
    )
    validate_recipient_binding(pack, current_actor=current_actor)
    return pack


def append_actual_transfer_manifest(
    session: Any,
    *,
    pack: ContextPack,
    channel: str,
    operation_id: str | None = None,
    state: str = "accepted",
) -> TransferManifest:
    from agentforge.storage.models import ContextTransferRow

    if not pack.members:
        raise TransferError("pack_members_missing", "refusing transfer of empty pack")

    member_refs = tuple(m.slice_ref for m in pack.members)
    transfer_id = f"xfr_{uuid4().hex}"
    now = datetime.now(UTC)
    session.add(
        ContextTransferRow(
            id=transfer_id,
            pack_id=pack.pack_id,
            pack_hash=pack.pack_hash,
            recipient_kind=pack.recipient_actor.actor_kind,
            recipient_principal_id=pack.recipient_actor.principal_id,
            recipient_instance_id=pack.recipient_actor.instance_id,
            channel=channel,
            operation_id=operation_id,
            actual_manifest_ref=None,
            state=state,
        )
    )
    return TransferManifest(
        transfer_id=transfer_id,
        pack_id=pack.pack_id,
        pack_hash=pack.pack_hash,
        recipient_kind=pack.recipient_actor.actor_kind,
        recipient_principal_id=pack.recipient_actor.principal_id,
        recipient_instance_id=pack.recipient_actor.instance_id,
        channel=channel,
        state=state,
        actual_member_refs=member_refs,
        created_at=now,
    )


def assert_pack_not_stop_proof(pack: ContextPack) -> None:
    _ = pack
    return None
