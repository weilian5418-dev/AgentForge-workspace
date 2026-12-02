"""Actual context manifest assembly and egress revalidation (D17-04)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from agentforge.builtin.contracts import BuiltinContextFragment, BuiltinContextManifest
from agentforge.contracts.providers import ModelCallCreateRequest


class BuiltinContextError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


SourceKind = Literal[
    "system_policy",
    "user_goal",
    "role_message",
    "file_snippet",
    "tool_result",
    "summary",
    "tool_definition",
]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def resolve_builtin_context(
    *,
    system_policy: str | None = None,
    user_goal: str | None = None,
    role_messages: list[dict[str, Any]] | None = None,
    file_snippets: list[dict[str, Any]] | None = None,
    tool_results: list[dict[str, Any]] | None = None,
    summaries: list[dict[str, Any]] | None = None,
    tool_definitions: list[dict[str, Any]] | None = None,
) -> list[BuiltinContextFragment]:
    """Build typed fragments from trusted control-service inputs only."""
    fragments: list[BuiltinContextFragment] = []

    def _add(
        *,
        kind: SourceKind,
        text: str,
        source_ref: str | None = None,
        source_version: str | None = None,
        purpose: str,
    ) -> None:
        raw = text.encode("utf-8")
        fragments.append(
            BuiltinContextFragment(
                fragment_id=f"frag_{uuid.uuid4().hex[:12]}",
                source_kind=kind,
                source_ref=source_ref,
                source_version=source_version,
                content_hash=_sha256_bytes(raw),
                byte_count=len(raw),
                purpose=purpose,
            )
        )

    if system_policy:
        _add(kind="system_policy", text=system_policy, purpose="platform_policy")
    if user_goal:
        _add(kind="user_goal", text=user_goal, purpose="user_goal")
    for msg in role_messages or []:
        content = str(msg.get("content") or "")
        _add(
            kind="role_message",
            text=content,
            source_ref=str(msg.get("messageId") or msg.get("id") or "") or None,
            source_version=str(msg.get("version") or "") or None,
            purpose="role_message",
        )
    for snip in file_snippets or []:
        content = str(snip.get("content") or "")
        claimed = snip.get("contentHash")
        actual = _sha256_text(content)
        if claimed and claimed != actual:
            raise BuiltinContextError(
                "STALE_FRAGMENT_HASH",
                "file snippet content does not match claimed contentHash",
            )
        _add(
            kind="file_snippet",
            text=content,
            source_ref=str(snip.get("path") or snip.get("objectRef") or "") or None,
            source_version=str(snip.get("version") or snip.get("expectedHash") or "") or None,
            purpose="file_snippet",
        )
    for tr in tool_results or []:
        content = str(tr.get("content") or tr.get("text") or "")
        _add(
            kind="tool_result",
            text=content,
            source_ref=str(tr.get("operationId") or tr.get("toolCallId") or "") or None,
            source_version=str(tr.get("version") or "") or None,
            purpose="tool_result",
        )
    for summary in summaries or []:
        content = str(summary.get("content") or "")
        _add(
            kind="summary",
            text=content,
            source_ref=str(summary.get("summaryId") or "") or None,
            source_version=str(summary.get("version") or "") or None,
            purpose="authorized_summary",
        )
    for tool in tool_definitions or []:
        canonical = json.dumps(tool, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        _add(
            kind="tool_definition",
            text=canonical,
            source_ref=str((tool.get("function") or {}).get("name") or tool.get("name") or "")
            or None,
            purpose="tool_definition",
        )
    return fragments


def build_actual_context_manifest(
    *,
    grant_id: str,
    provider_id: str,
    provider_config_version: int,
    fragments: list[BuiltinContextFragment],
    session_id: str | None = None,
    toolset_hash: str | None = None,
) -> BuiltinContextManifest:
    return BuiltinContextManifest(
        manifest_id=f"bctx_{uuid.uuid4().hex[:16]}",
        session_id=session_id,
        grant_id=grant_id,
        provider_id=provider_id,
        provider_config_version=provider_config_version,
        fragments=fragments,
        toolset_hash=toolset_hash,
        created_at=datetime.now(UTC),
    )


def revalidate_context_for_egress(
    *,
    manifest: BuiltinContextManifest,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    allowed_source_refs: set[str] | None = None,
    forbidden_hashes: set[str] | None = None,
) -> None:
    """Reject egress when actual bytes diverge from authorized fragment hashes."""
    allowed = allowed_source_refs or set()
    forbidden = forbidden_hashes or set()
    authorized_hashes = {f.content_hash for f in manifest.fragments}

    for msg in messages:
        content = msg.get("content")
        if content is None:
            continue
        text = content if isinstance(content, str) else json.dumps(content, sort_keys=True)
        digest = _sha256_text(text)
        if digest in forbidden:
            raise BuiltinContextError("SECRET_EGRESS_BLOCKED", "message content is forbidden")
        role = str(msg.get("role") or "")
        if role in {"system", "user"} and digest not in authorized_hashes:
            raise BuiltinContextError(
                "UNAUTHORIZED_EGRESS",
                f"message role={role} content hash not present in context manifest",
            )

    for frag in manifest.fragments:
        if frag.source_kind in {"file_snippet", "tool_result", "summary"} and frag.source_ref:
            if allowed and frag.source_ref not in allowed:
                raise BuiltinContextError(
                    "CROSS_ROLE_SOURCE",
                    f"fragment source {frag.source_ref} is outside current role scope",
                )
        if frag.content_hash in forbidden:
            raise BuiltinContextError("SECRET_EGRESS_BLOCKED", "fragment hash is forbidden")

    if tools:
        for tool in tools:
            canonical = json.dumps(tool, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            digest = _sha256_text(canonical)
            tool_frags = [f for f in manifest.fragments if f.source_kind == "tool_definition"]
            if tool_frags and digest not in {f.content_hash for f in tool_frags}:
                raise BuiltinContextError(
                    "UNAUTHORIZED_TOOL_DEF",
                    "tool definition not present in context manifest",
                )


def attach_manifest_to_model_request(
    request: ModelCallCreateRequest,
    *,
    fragments: list[BuiltinContextFragment],
) -> ModelCallCreateRequest:
    """Validate request message hashes against fragments before Gateway invoke."""
    authorized = {f.content_hash for f in fragments}
    for msg in request.messages:
        content = msg.get("content")
        if not isinstance(content, str):
            continue
        if _sha256_text(content) not in authorized and str(msg.get("role")) in {
            "system",
            "user",
        }:
            raise BuiltinContextError(
                "UNAUTHORIZED_EGRESS",
                "request message missing from builtin context fragments",
            )
    return request
