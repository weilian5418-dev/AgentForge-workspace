"""Effective read scope resolution — component-wise path matching (D14-03)."""

from __future__ import annotations

from pathlib import PurePosixPath

from agentforge.contracts.common import dump_contract
from agentforge.contracts.retrieval import (
    EffectiveReadScope,
    ReadScopeSpec,
    RetrievalActor,
    RetrievedSlice,
)
from agentforge.driver.binding import sha256_hex


class ScopeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _parts(path: str) -> tuple[str, ...]:
    normalized = path.replace("\\", "/").rstrip("/")
    pure = PurePosixPath(normalized)
    if pure.is_absolute() or ".." in pure.parts or pure.drive:
        raise ScopeError("unsafe_path", f"unsafe path: {path}")
    return pure.parts


def path_in_scopes(relative_path: str, scopes: list[ReadScopeSpec]) -> bool:
    """Match by path components. Never use startswith (src/api vs src/api_keys)."""
    try:
        target = _parts(relative_path)
    except ScopeError:
        return False
    target_key = tuple(p.casefold() for p in target)
    for scope in scopes:
        raw = str(scope.path)
        if scope.kind == "file":
            try:
                allowed = _parts(raw)
            except ScopeError:
                continue
            if tuple(p.casefold() for p in allowed) == target_key:
                return True
            continue
        # directory: exact directory or descendant
        try:
            allowed = _parts(raw.rstrip("/"))
        except ScopeError:
            continue
        allowed_key = tuple(p.casefold() for p in allowed)
        if target_key == allowed_key:
            return True
        if len(target_key) > len(allowed_key) and target_key[: len(allowed_key)] == allowed_key:
            return True
    return False


def scope_hash(scopes: list[ReadScopeSpec], *, secret_policy_version: str) -> str:
    payload = {
        "scopes": [dump_contract(s) for s in sorted(scopes, key=lambda s: (s.kind, s.path))],
        "secretPolicyVersion": secret_policy_version,
    }
    return sha256_hex(payload)


def resolve_effective_read_scope(
    *,
    actor: RetrievalActor,
    work_package_scopes: list[str] | list[ReadScopeSpec],
    allowed_source_snapshot_ids: list[str] | None = None,
    secret_policy_version: str = "secret-policy-v1",
) -> EffectiveReadScope:
    specs: list[ReadScopeSpec] = []
    for item in work_package_scopes:
        if isinstance(item, ReadScopeSpec):
            specs.append(item)
            continue
        text = str(item)
        # Legacy RelativePath strings are exact-file only (plan §7.2) — do not invent directory.
        if text.endswith("/") or text.endswith("\\"):
            specs.append(ReadScopeSpec(kind="directory", path=text))
        else:
            specs.append(ReadScopeSpec(kind="file", path=text))
    if not specs:
        raise ScopeError("scope_empty", "effective read scope requires at least one path")
    digest = scope_hash(specs, secret_policy_version=secret_policy_version)
    return EffectiveReadScope(
        actor=actor,
        scopes=specs,
        allowed_source_snapshot_ids=list(allowed_source_snapshot_ids or []),
        secret_policy_version=secret_policy_version,
        scope_hash=digest,
    )


def authorize_search_scope(
    effective: EffectiveReadScope,
    *,
    source_snapshot_id: str,
    path_filter: list[str] | None = None,
) -> list[ReadScopeSpec]:
    if (
        effective.allowed_source_snapshot_ids
        and source_snapshot_id not in effective.allowed_source_snapshot_ids
    ):
        raise ScopeError("source_not_allowed", "source snapshot is outside effective scope")
    if not path_filter:
        return list(effective.scopes)
    # path_filter may only narrow, never expand.
    narrowed: list[ReadScopeSpec] = []
    for path in path_filter:
        if not path_in_scopes(path, effective.scopes):
            raise ScopeError("path_filter_denied", f"path filter outside grant: {path}")
        narrowed.append(ReadScopeSpec(kind="file", path=path))
    return narrowed


def authorize_fragment_read(
    effective: EffectiveReadScope,
    *,
    source_snapshot_id: str,
    relative_path: str,
    content_hash: str,
    expected_content_hash: str | None = None,
) -> None:
    if (
        effective.allowed_source_snapshot_ids
        and source_snapshot_id not in effective.allowed_source_snapshot_ids
    ):
        raise ScopeError("source_not_allowed", "source snapshot is outside effective scope")
    if not path_in_scopes(relative_path, effective.scopes):
        raise ScopeError("path_denied", f"path not in effective read scope: {relative_path}")
    if expected_content_hash is not None and expected_content_hash != content_hash:
        raise ScopeError("hash_mismatch", "fragment content hash does not match fixed source")


def authorize_context_recipient(
    pack_recipient: RetrievalActor,
    current_actor: RetrievalActor,
) -> None:
    if pack_recipient.project_id != current_actor.project_id:
        raise ScopeError("recipient_project_mismatch", "context pack recipient project mismatch")
    if pack_recipient.actor_kind != current_actor.actor_kind:
        raise ScopeError("recipient_kind_mismatch", "context pack recipient kind mismatch")
    if pack_recipient.principal_id != current_actor.principal_id:
        raise ScopeError("recipient_mismatch", "context pack is not bound to this actor")
    if pack_recipient.instance_id != current_actor.instance_id:
        raise ScopeError("recipient_instance_mismatch", "context pack instance mismatch")
    if pack_recipient.session_id != current_actor.session_id:
        raise ScopeError("recipient_session_mismatch", "context pack session mismatch")
    if pack_recipient.attempt_id != current_actor.attempt_id:
        raise ScopeError("recipient_attempt_mismatch", "context pack attempt mismatch")
    if pack_recipient.assignment_version != current_actor.assignment_version:
        raise ScopeError(
            "recipient_assignment_mismatch",
            "context pack assignment version mismatch",
        )
    if pack_recipient.execution_generation != current_actor.execution_generation:
        raise ScopeError(
            "recipient_generation_mismatch",
            "context pack execution generation mismatch",
        )
    if pack_recipient.grant_version != current_actor.grant_version:
        raise ScopeError("recipient_grant_mismatch", "context pack grant version mismatch")


def slice_path_authorized(
    effective: EffectiveReadScope, slice_obj: RetrievedSlice, path: str
) -> bool:
    try:
        authorize_fragment_read(
            effective,
            source_snapshot_id=slice_obj.source_snapshot_id,
            relative_path=path,
            content_hash=slice_obj.content_hash,
            expected_content_hash=slice_obj.content_hash,
        )
    except ScopeError:
        return False
    return True
