"""ContextPack construction bound to recipient (D14-12)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

# Any used for session and scope lists
from agentforge.contracts.retrieval import (
    ContextPack,
    ContextPackMember,
    EffectiveReadScope,
    RetrievalActor,
)
from agentforge.driver.binding import sha256_hex
from agentforge.retrieval.budgets import (
    ContextBudget,
    ContextItem,
    ContextPolicy,
    ContextSelection,
    recheck_final_budget,
    select_context_items,
)
from agentforge.retrieval.scopes import ScopeError, authorize_context_recipient, path_in_scopes


class ContextPackError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class PackCandidate:
    slice_ref: str
    content_hash: str
    relative_path: str
    text: str
    reason: str
    priority: str = "normal"  # mandatory|high|normal|low
    source_snapshot_id: str | None = None


@dataclass
class ContextPackResult:
    pack: ContextPack | None
    selection: ContextSelection
    status: str
    reason_code: str | None = None
    rendered_message: str | None = None


def _path_granted(path: str, scopes: list[Any]) -> bool:
    return path_in_scopes(path, scopes)


def _intersect_actor_scopes(
    builder_scope: EffectiveReadScope,
    recipient: RetrievalActor,
    recipient_scopes: EffectiveReadScope,
) -> EffectiveReadScope:
    """Final pack content must satisfy both builder and recipient scopes."""
    from agentforge.contracts.retrieval import ReadScopeSpec
    from agentforge.retrieval.scopes import scope_hash

    if builder_scope.actor.project_id != recipient.project_id:
        raise ContextPackError("project_mismatch", "builder/recipient project mismatch")
    authorize_context_recipient(recipient_scopes.actor, recipient)

    allowed: list[ReadScopeSpec] = []
    for spec in recipient_scopes.scopes:
        if spec.kind == "file":
            if _path_granted(str(spec.path), builder_scope.scopes):
                allowed.append(spec)
            continue
        # directory: keep only if builder also grants this directory (exact or parent dir).
        dir_path = str(spec.path).rstrip("/")
        probe = f"{dir_path}/__pack__"
        if _path_granted(probe, builder_scope.scopes) or any(
            s.kind == "directory" and str(s.path).rstrip("/") == dir_path
            for s in builder_scope.scopes
        ):
            allowed.append(spec)

    if not allowed:
        raise ContextPackError("scope_intersection_empty", "no shared read scope for recipient")

    # Distinguish "unrestricted" (None sentinel via missing field) from empty allow-list.
    # Both sides must declare allow-lists; empty intersection is deny (F02).
    builder_sources = list(builder_scope.allowed_source_snapshot_ids)
    recipient_sources = list(recipient_scopes.allowed_source_snapshot_ids)
    if not builder_sources or not recipient_sources:
        raise ContextPackError(
            "source_allowlist_required",
            "builder and recipient must declare allowed source snapshot ids",
        )
    source_ids = [sid for sid in recipient_sources if sid in set(builder_sources)]
    if not source_ids:
        raise ContextPackError(
            "source_intersection_empty",
            "no shared allowed source snapshots between builder and recipient",
        )
    digest = scope_hash(allowed, secret_policy_version=recipient_scopes.secret_policy_version)
    return EffectiveReadScope(
        actor=recipient,
        scopes=allowed,
        allowed_source_snapshot_ids=source_ids,
        secret_policy_version=recipient_scopes.secret_policy_version,
        scope_hash=digest,
    )


def select_for_pack(
    candidates: list[PackCandidate],
    *,
    effective: EffectiveReadScope,
    budget: ContextBudget | None = None,
    policy: ContextPolicy | None = None,
) -> ContextSelection:
    items: list[ContextItem] = []
    omitted_mandatory: list[tuple[ContextItem, str]] = []
    allow = set(effective.allowed_source_snapshot_ids)
    for cand in candidates:
        priority = (
            cand.priority if cand.priority in {"mandatory", "high", "normal", "low"} else "normal"
        )
        if not cand.source_snapshot_id:
            if priority == "mandatory":
                omitted_mandatory.append(
                    (
                        ContextItem(
                            item_id=cand.slice_ref,
                            slice_ref=cand.slice_ref,
                            content_hash=cand.content_hash,
                            text=cand.text,
                            reason=cand.reason,
                            priority="mandatory",
                        ),
                        "source_snapshot_required",
                    )
                )
            continue
        if cand.source_snapshot_id not in allow:
            if priority == "mandatory":
                omitted_mandatory.append(
                    (
                        ContextItem(
                            item_id=cand.slice_ref,
                            slice_ref=cand.slice_ref,
                            content_hash=cand.content_hash,
                            text=cand.text,
                            reason=cand.reason,
                            priority="mandatory",
                        ),
                        "source_not_allowed",
                    )
                )
            continue
        if not path_in_scopes(cand.relative_path, effective.scopes):
            if priority == "mandatory":
                omitted_mandatory.append(
                    (
                        ContextItem(
                            item_id=cand.slice_ref,
                            slice_ref=cand.slice_ref,
                            content_hash=cand.content_hash,
                            text=cand.text,
                            reason=cand.reason,
                            priority="mandatory",
                        ),
                        "path_denied",
                    )
                )
            continue
        items.append(
            ContextItem(
                item_id=cand.slice_ref,
                slice_ref=cand.slice_ref,
                content_hash=cand.content_hash,
                text=cand.text,
                reason=cand.reason,
                priority=priority,  # type: ignore[arg-type]
            )
        )
    if omitted_mandatory:
        selection = ContextSelection(
            status="needs_input",
            reason_code=omitted_mandatory[0][1],
            omitted=omitted_mandatory,
        )
        return selection
    return select_context_items(items, policy or ContextPolicy(), budget or ContextBudget())


def render_context_message(selection: ContextSelection, *, objective: str) -> str:
    lines = ["# Context", f"Objective: {objective}", ""]
    for item in selection.selected:
        lines.append(f"## {item.reason}")
        lines.append(f"<!-- slice:{item.slice_ref} hash:{item.content_hash} -->")
        lines.append(item.text)
        lines.append("")
    if selection.omitted:
        lines.append("## Omitted")
        for item, reason in selection.omitted:
            lines.append(f"- {item.slice_ref}: {reason}")
    return "\n".join(lines)


def build_context_pack(
    *,
    builder_scope: EffectiveReadScope,
    recipient: RetrievalActor,
    recipient_scope: EffectiveReadScope,
    run_id: str,
    candidates: list[PackCandidate],
    policy_ref: str = "context-policy-v1",
    objective: str = "",
    budget: ContextBudget | None = None,
    session: Any | None = None,
    store: Any | None = None,
) -> ContextPackResult:
    try:
        effective = _intersect_actor_scopes(builder_scope, recipient, recipient_scope)
    except (ContextPackError, ScopeError) as exc:
        code = getattr(exc, "code", "scope_error")
        return ContextPackResult(
            pack=None,
            selection=ContextSelection(status="needs_input", reason_code=code),
            status="needs_input",
            reason_code=code,
        )

    budget = budget or ContextBudget()
    selection = select_for_pack(candidates, effective=effective, budget=budget)
    if selection.status == "needs_input":
        return ContextPackResult(
            pack=None,
            selection=selection,
            status="needs_input",
            reason_code=selection.reason_code,
        )

    rendered = render_context_message(selection, objective=objective or "task")
    selection = recheck_final_budget(selection, budget, rendered_message=rendered)
    if selection.status == "needs_input":
        return ContextPackResult(
            pack=None,
            selection=selection,
            status="needs_input",
            reason_code=selection.reason_code,
            rendered_message=rendered,
        )

    members = [
        ContextPackMember(
            slice_ref=item.slice_ref,
            content_hash=item.content_hash,
            reason=item.reason[:512],
            bytes_budget=item.size(),
        )
        for item in selection.selected
    ]
    source_versions_hash = sha256_hex(
        {
            "sources": sorted(
                {
                    c.source_snapshot_id
                    for c in candidates
                    if c.source_snapshot_id and c.slice_ref in {m.slice_ref for m in members}
                }
            )
        }
    )
    policy_hash = sha256_hex({"policyRef": policy_ref, "strategy": "context-select-v1"})
    member_text_hashes = [
        {
            "sliceRef": item.slice_ref,
            "contentHash": item.content_hash,
            "textHash": sha256_hex(item.text),
            "bytes": item.size(),
        }
        for item in selection.selected
    ]
    rendered_hash = sha256_hex(rendered)
    pack_hash = sha256_hex(
        {
            "runId": run_id,
            "recipient": recipient.model_dump(by_alias=True),
            "members": member_text_hashes,
            "renderedMessageHash": rendered_hash,
            "sourceVersionsHash": source_versions_hash,
            "policyHash": policy_hash,
            "objective": objective,
            "missing": [f"{i.slice_ref}:{r}" for i, r in selection.omitted][:32],
        }
    )
    pack = ContextPack(
        pack_id=f"pck_{uuid4().hex}",
        run_id=run_id,
        recipient_actor=recipient,
        source_versions_hash=source_versions_hash,
        policy_hash=policy_hash,
        pack_hash=pack_hash,
        members=members,
        missing_reads=[f"{i.slice_ref}:{r}" for i, r in selection.omitted][:32],
        status="partial" if selection.status == "partial" else "ready",
        created_at=datetime.now(UTC),
    )

    manifest_object_ref: str | None = None
    if store is not None:
        from agentforge.retrieval.slice_store import persist_pack_manifest, persist_to_store
        from agentforge.retrieval.slices import SliceError, resolve_slice_ref

        for item in selection.selected:
            try:
                desc = resolve_slice_ref(item.slice_ref, store=store)
                persist_to_store(store, item.slice_ref, desc)
            except SliceError:
                pass
        manifest_object_ref = persist_pack_manifest(
            store,
            {
                "packId": pack.pack_id,
                "packHash": pack_hash,
                "runId": run_id,
                "renderedMessageHash": rendered_hash,
                "sourceVersionsHash": source_versions_hash,
                "policyHash": policy_hash,
                "status": pack.status,
                "members": [
                    {
                        "sliceRef": item.slice_ref,
                        "contentHash": item.content_hash,
                        "textHash": sha256_hex(item.text),
                        "reason": item.reason,
                        "bytes": item.size(),
                        "relativePath": next(
                            (c.relative_path for c in candidates if c.slice_ref == item.slice_ref),
                            "",
                        ),
                        "sourceSnapshotId": next(
                            (
                                c.source_snapshot_id
                                for c in candidates
                                if c.slice_ref == item.slice_ref
                            ),
                            None,
                        ),
                        "text": item.text,
                    }
                    for item in selection.selected
                ],
                "missingReads": list(pack.missing_reads),
            },
        )

    if session is not None:
        from agentforge.storage.models import ContextDependencyRow, ContextPackRow

        session.add(
            ContextPackRow(
                id=pack.pack_id,
                project_id=recipient.project_id,
                run_id=run_id,
                recipient_kind=recipient.actor_kind,
                recipient_principal_id=recipient.principal_id,
                recipient_instance_id=recipient.instance_id,
                recipient_attempt_id=recipient.attempt_id,
                recipient_session_id=recipient.session_id,
                recipient_assignment_version=recipient.assignment_version,
                recipient_execution_generation=recipient.execution_generation,
                recipient_grant_version=recipient.grant_version,
                source_versions_hash=source_versions_hash,
                policy_hash=policy_hash,
                pack_hash=pack_hash,
                manifest_object_ref=manifest_object_ref,
                status=pack.status,
                created_at=pack.created_at,
                expires_at=pack.expires_at,
            )
        )
        from agentforge.retrieval.slices import SliceError, resolve_slice_ref

        for member in members:
            cand = next((c for c in candidates if c.slice_ref == member.slice_ref), None)
            source_snapshot_id = cand.source_snapshot_id if cand else None
            if not source_snapshot_id:
                continue
            file_id: str | None = None
            generation_id: str | None = None
            try:
                desc = resolve_slice_ref(member.slice_ref)
                file_id = desc.file_id
                generation_id = desc.generation_id
            except SliceError:
                file_id = None
            session.add(
                ContextDependencyRow(
                    id=f"dep_{uuid4().hex}",
                    dependent_kind="context_pack",
                    dependent_id=pack.pack_id,
                    source_id=source_snapshot_id,
                    file_id=file_id,
                    content_hash=member.content_hash,
                    contract_ref=member.slice_ref,
                    # contract_hash holds generation id for exact generation invalidation (R07).
                    contract_hash=generation_id,
                    dependency_kind="slice_member",
                )
            )

    return ContextPackResult(
        pack=pack,
        selection=selection,
        status=pack.status,
        reason_code=selection.reason_code,
        rendered_message=rendered,
    )
