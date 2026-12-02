"""Bridge from tooling prepare/dispatch to platform_tool authorization."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from agentforge.permissions.action import ActionDescriptor, action_descriptor_digest
from agentforge.permissions.evaluator import EvaluationResult
from agentforge.permissions.platform_actions import (
    ToolSubject,
    build_tool_action_descriptor,
    evaluate_platform_tool_action,
)
from agentforge.storage.models import PlatformActionAuthorizationRow
from agentforge.tooling.contracts import McpCallScope, ToolActionParams, ToolInputManifest


class ToolAuthorizationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def hash_arguments(arguments: dict[str, Any]) -> str:
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_tool_input_manifest(
    *,
    arguments: dict[str, Any],
    object_refs: list[str] | None = None,
    resource_targets: list[str] | None = None,
) -> ToolInputManifest:
    raw = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return ToolInputManifest(
        arguments_hash=hash_arguments(arguments),
        argument_keys=sorted(str(k) for k in arguments),
        object_refs=list(object_refs or []),
        resource_targets=list(resource_targets or []),
        total_input_bytes=len(raw.encode("utf-8")),
    )


def input_manifest_hash(manifest: ToolInputManifest) -> str:
    payload = manifest.model_dump(by_alias=True, mode="json")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_call_scope(scope: McpCallScope) -> str:
    return scope.as_scope_string()


def prepare_action_descriptor(
    *,
    subject: ToolSubject,
    params: ToolActionParams,
    call_scope: McpCallScope,
) -> tuple[ActionDescriptor, str]:
    scope = build_call_scope(call_scope)
    descriptor = build_tool_action_descriptor(subject=subject, params=params, scope=scope)
    return descriptor, action_descriptor_digest(descriptor)


def evaluate_prepared_call(
    *,
    descriptor: ActionDescriptor,
    authorization: PlatformActionAuthorizationRow | None,
    mode: str = "execute",
) -> EvaluationResult:
    if mode not in {"preflight", "execute"}:
        raise ToolAuthorizationError("invalid_mode", f"Unknown evaluation mode: {mode}")
    return evaluate_platform_tool_action(
        descriptor=descriptor,
        authorization=authorization,
        mode=mode,  # type: ignore[arg-type]
    )
