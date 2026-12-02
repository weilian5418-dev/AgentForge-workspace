"""Incremental reuse and dependency invalidation (D14-11)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from agentforge.contracts.retrieval import SourceFileEntry
from agentforge.retrieval.exclude import SECRET_POLICY_VERSION, apply_index_exclusion

ChangeKind = Literal["unchanged", "added", "removed", "modified", "renamed"]


@dataclass(frozen=True)
class ManifestFileKey:
    path: str
    raw_hash: str
    extractor_version: str
    policy_hash: str


@dataclass(frozen=True)
class FileDiff:
    path: str
    kind: ChangeKind
    old_hash: str | None = None
    new_hash: str | None = None
    old_path: str | None = None


@dataclass(frozen=True)
class ManifestDiff:
    added: tuple[FileDiff, ...]
    removed: tuple[FileDiff, ...]
    modified: tuple[FileDiff, ...]
    unchanged: tuple[FileDiff, ...]
    # Same content hash at different path → new path binding (not silent rename reuse of auth).
    path_rebound: tuple[FileDiff, ...]


@dataclass(frozen=True)
class ReuseDecision:
    path: str
    reuse: bool
    reason_code: str


@dataclass(frozen=True)
class InvalidationResult:
    invalidated_ids: tuple[str, ...]
    reason_code: str
    stale_for_current: bool


def _key(
    path: str,
    raw_hash: str,
    *,
    extractor_version: str,
    policy_hash: str,
) -> ManifestFileKey:
    return ManifestFileKey(
        path=path,
        raw_hash=raw_hash,
        extractor_version=extractor_version,
        policy_hash=policy_hash,
    )


def diff_source_manifests(
    old_files: list[SourceFileEntry] | tuple[SourceFileEntry, ...],
    new_files: list[SourceFileEntry] | tuple[SourceFileEntry, ...],
    *,
    extractor_version: str,
    policy_hash: str,
) -> ManifestDiff:
    old_by_path = {f.relative_path: f for f in old_files}
    new_by_path = {f.relative_path: f for f in new_files}
    old_hash_to_paths: dict[str, list[str]] = {}
    for f in old_files:
        old_hash_to_paths.setdefault(f.content_hash, []).append(f.relative_path)

    added: list[FileDiff] = []
    removed: list[FileDiff] = []
    modified: list[FileDiff] = []
    unchanged: list[FileDiff] = []
    path_rebound: list[FileDiff] = []

    for path, new in new_by_path.items():
        old = old_by_path.get(path)
        if old is None:
            # Content may have lived under another path — still a new path binding.
            prior_paths = [
                p for p in old_hash_to_paths.get(new.content_hash, []) if p not in new_by_path
            ]
            if prior_paths and prior_paths[0] not in new_by_path:
                path_rebound.append(
                    FileDiff(
                        path=path,
                        kind="renamed",
                        old_hash=new.content_hash,
                        new_hash=new.content_hash,
                        old_path=prior_paths[0],
                    )
                )
            else:
                added.append(FileDiff(path=path, kind="added", new_hash=new.content_hash))
            continue
        if old.content_hash == new.content_hash:
            unchanged.append(
                FileDiff(
                    path=path,
                    kind="unchanged",
                    old_hash=old.content_hash,
                    new_hash=new.content_hash,
                )
            )
        else:
            modified.append(
                FileDiff(
                    path=path, kind="modified", old_hash=old.content_hash, new_hash=new.content_hash
                )
            )

    for path, old in old_by_path.items():
        if path not in new_by_path:
            # Skip if already recorded as rename source.
            if any(d.old_path == path for d in path_rebound):
                continue
            removed.append(FileDiff(path=path, kind="removed", old_hash=old.content_hash))

    return ManifestDiff(
        added=tuple(added),
        removed=tuple(removed),
        modified=tuple(modified),
        unchanged=tuple(unchanged),
        path_rebound=tuple(path_rebound),
    )


def reuse_unchanged_extraction(
    diff: ManifestDiff,
    *,
    previous_extractor_version: str,
    current_extractor_version: str,
    previous_policy_hash: str,
    current_policy_hash: str,
    secret_policy_tightened: bool = False,
) -> list[ReuseDecision]:
    """Reuse only when path+rawHash+extractor+policy are identical and secrets not tightened."""
    decisions: list[ReuseDecision] = []
    if secret_policy_tightened or previous_policy_hash != current_policy_hash:
        for item in diff.unchanged:
            decisions.append(
                ReuseDecision(path=item.path, reuse=False, reason_code="secret_policy_reeval")
            )
        for item in (*diff.added, *diff.modified, *diff.path_rebound):
            decisions.append(ReuseDecision(path=item.path, reuse=False, reason_code="must_rebuild"))
        for item in diff.removed:
            decisions.append(ReuseDecision(path=item.path, reuse=False, reason_code="removed"))
        return decisions

    if previous_extractor_version != current_extractor_version:
        for item in (*diff.unchanged, *diff.added, *diff.modified, *diff.path_rebound):
            decisions.append(
                ReuseDecision(path=item.path, reuse=False, reason_code="extractor_changed")
            )
        return decisions

    for item in diff.unchanged:
        decisions.append(
            ReuseDecision(
                path=item.path,
                reuse=True,
                reason_code="same_path_hash_profile",
            )
        )
    for item in diff.added:
        decisions.append(ReuseDecision(path=item.path, reuse=False, reason_code="added"))
    for item in diff.modified:
        decisions.append(ReuseDecision(path=item.path, reuse=False, reason_code="modified"))
    for item in diff.path_rebound:
        # New path binding even if bytes identical — do not inherit old authorization identity.
        decisions.append(ReuseDecision(path=item.path, reuse=False, reason_code="path_rebound"))
    for item in diff.removed:
        decisions.append(ReuseDecision(path=item.path, reuse=False, reason_code="removed"))
    return decisions


def revalidate_cached_result(
    *,
    relative_path: str,
    content_hash: str,
    raw: bytes | None,
    cached_policy_version: str,
    current_policy_version: str = SECRET_POLICY_VERSION,
) -> tuple[bool, str | None]:
    """Return (still_valid, reason). Secret tighten or content deny invalidates cache."""
    if cached_policy_version != current_policy_version:
        return False, "secret_policy_version_changed"
    if raw is None:
        return False, "object_unavailable"
    actual = __import__("hashlib").sha256(raw).hexdigest()
    if actual != content_hash:
        return False, "content_hash_mismatch"
    decision = apply_index_exclusion(relative_path, size=len(raw), content=raw)
    if decision.excluded:
        return False, decision.reason_code or "now_excluded"
    return True, None


def invalidate_dependents(
    session: Any,
    *,
    source_id: str | None = None,
    generation_id: str | None = None,
    content_hash: str | None = None,
    reason_code: str = "source_changed",
) -> InvalidationResult:
    """Mark context packs/summaries that depend on a source/generation as invalidated."""
    from sqlalchemy import select

    from agentforge.storage.models import (
        ContextDependencyRow,
        ContextPackRow,
        ContextSummaryRow,
    )

    deps_q = select(ContextDependencyRow)
    if source_id is not None:
        deps_q = deps_q.where(ContextDependencyRow.source_id == source_id)
    if content_hash is not None:
        deps_q = deps_q.where(ContextDependencyRow.content_hash == content_hash)
    if generation_id is not None:
        # Generation id is stored in contract_hash — never compare against source_id (R07).
        deps_q = deps_q.where(ContextDependencyRow.contract_hash == generation_id)
    deps = list(session.scalars(deps_q).all())
    if generation_id is not None:
        # Defense in depth for non-SQL test ledgers / partial query stubs.
        deps = [d for d in deps if getattr(d, "contract_hash", None) == generation_id]

    invalidated: list[str] = []
    for dep in deps:
        if dep.dependent_kind == "context_pack":
            pack = session.get(ContextPackRow, dep.dependent_id)
            if pack is not None and pack.status != "invalidated":
                pack.status = "invalidated"
                invalidated.append(pack.id)
        elif dep.dependent_kind == "context_summary":
            summary = session.get(ContextSummaryRow, dep.dependent_id)
            if summary is not None and summary.status != "invalidated":
                summary.status = "invalidated"
                invalidated.append(summary.id)
        else:
            invalidated.append(dep.dependent_id)

    return InvalidationResult(
        invalidated_ids=tuple(dict.fromkeys(invalidated)),
        reason_code=reason_code,
        stale_for_current=True,
    )


def policy_hash_for(*, secret_policy_version: str, index_policy_version: str) -> str:
    from agentforge.driver.binding import sha256_hex

    return sha256_hex(
        {
            "secretPolicyVersion": secret_policy_version,
            "indexPolicyVersion": index_policy_version,
        }
    )
