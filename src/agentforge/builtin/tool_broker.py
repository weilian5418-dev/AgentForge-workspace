"""Trusted tool broker — authorize then execute via Runner (D17-07/08)."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langgraph.types import interrupt
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.builtin.authorization import (
    BUILTIN_AUTHORITY,
    build_builtin_action,
    consume_builtin_authorization,
    evaluate_builtin_action,
    open_action_wait,
)
from agentforge.builtin.repository import BuiltinRepository
from agentforge.permissions.action import action_descriptor_digest
from agentforge.permissions.platform_actions import ToolSubject, resolve_tool_subject
from agentforge.runner.paths import RunnerPathError, resolve_workspace_root
from agentforge.runner.profiles import execute_profile
from agentforge.storage.models import BuiltinStepRow, PlatformActionAuthorizationRow


@dataclass
class BrokerRuntime:
    session: Session
    repo: BuiltinRepository
    subject: ToolSubject
    workspace_root: Path
    session_id: str
    scope: str = "builtin"


class BuiltinToolBroker:
    def __init__(self, runtime: BrokerRuntime) -> None:
        self.rt = runtime

    def _lookup_authorization(self, digest: str) -> PlatformActionAuthorizationRow | None:
        return self.rt.session.scalar(
            select(PlatformActionAuthorizationRow).where(
                PlatformActionAuthorizationRow.action_digest == digest,
                PlatformActionAuthorizationRow.session_ref == self.rt.subject.session_ref,
                PlatformActionAuthorizationRow.authority == BUILTIN_AUTHORITY,
            )
        )

    def invoke(self, tool_name: str, args: dict[str, Any]) -> str:
        op = _tool_to_operation(tool_name)
        params = _normalize_args(tool_name, args)
        descriptor = build_builtin_action(
            subject=self.rt.subject,
            operation_type=op,
            params=params,
            scope=self.rt.scope,
        )
        digest = action_descriptor_digest(descriptor)
        auth = self._lookup_authorization(digest)
        preflight = evaluate_builtin_action(
            descriptor=descriptor, authorization=auth, mode="preflight"
        )
        # Public interrupt API: pause before side effects; on resume re-check grant.
        while preflight.verdict == "ask":
            wait = open_action_wait(
                self.rt.session,
                session_id=self.rt.session_id,
                descriptor=descriptor,
                principal=self.rt.subject.principal,
                run_id=self.rt.subject.run_id,
                role_id=self.rt.subject.role_id,
            )
            interrupt(
                {
                    "kind": "builtin_action_approval",
                    "requestId": wait["requestId"],
                    "actionDigest": wait["actionDigest"],
                    "operationType": op,
                    "toolName": tool_name,
                }
            )
            auth = self._lookup_authorization(digest)
            preflight = evaluate_builtin_action(
                descriptor=descriptor, authorization=auth, mode="preflight"
            )
        if preflight.verdict != "allow":
            return json.dumps(
                {
                    "status": "denied",
                    "reason": preflight.code,
                    "detail": preflight.detail,
                    "toolName": tool_name,
                },
                ensure_ascii=False,
            )

        execute = evaluate_builtin_action(descriptor=descriptor, authorization=auth, mode="execute")
        if execute.verdict != "allow" or auth is None:
            return json.dumps(
                {
                    "status": "denied",
                    "reason": execute.code,
                    "detail": execute.detail,
                    "toolName": tool_name,
                },
                ensure_ascii=False,
            )

        operation_id = f"bop_{uuid.uuid4().hex[:16]}"
        if not consume_builtin_authorization(auth, operation_id=operation_id):
            return json.dumps(
                {
                    "status": "denied",
                    "reason": "grant_consume_failed",
                    "detail": "authorization could not be consumed once",
                    "toolName": tool_name,
                },
                ensure_ascii=False,
            )

        result = self._execute(tool_name, params, operation_id=operation_id)
        self.rt.repo.insert_step_idempotently(
            session_id=self.rt.session_id,
            logical_step_id=f"tool_{operation_id}",
            kind="tool",
            request_hash=hashlib.sha256(
                json.dumps({"tool": tool_name, "params": params}, sort_keys=True).encode()
            ).hexdigest(),
            instance_attempt_id=self.rt.subject.attempt_id,
            graph_tool_call_id=str(args.get("_tool_call_id") or "") or None,
            status="succeeded" if result.get("status") == "succeeded" else "failed",
        )
        row = self.rt.session.scalar(
            select(BuiltinStepRow).where(BuiltinStepRow.logical_step_id == f"tool_{operation_id}")
        )
        if row is not None:
            row.tool_operation_ref = operation_id
            row.result_object_ref = None
        self.rt.session.flush()
        return json.dumps(result, ensure_ascii=False)

    def _execute(
        self, tool_name: str, params: dict[str, Any], *, operation_id: str
    ) -> dict[str, Any]:
        root = self.rt.workspace_root
        try:
            if tool_name == "list_paths":
                out = execute_profile(
                    "collect_candidates",
                    workspace_root=root,
                    params={"path": params.get("path", ".")},
                )
            elif tool_name == "read_file":
                out = execute_profile(
                    "read_snippet",
                    workspace_root=root,
                    params={
                        "path": params["path"],
                        "maxBytes": params.get("max_bytes") or params.get("maxBytes") or 64_000,
                    },
                )
                expected = params.get("expected_hash") or params.get("expectedHash")
                if expected and out.get("status") == "succeeded" and out.get("encoding") == "utf-8":
                    actual = hashlib.sha256(str(out.get("content") or "").encode()).hexdigest()
                    if actual != expected:
                        return {
                            "status": "failed",
                            "errorCode": "STALE_INPUT",
                            "detail": "file hash mismatch",
                            "operationId": operation_id,
                        }
            elif tool_name == "propose_write":
                out = execute_profile(
                    "atomic_write",
                    workspace_root=root,
                    params={
                        "path": params["path"],
                        "content": params["content"],
                        "expectedOldHash": params.get("expected_old_hash")
                        or params.get("expectedOldHash"),
                    },
                )
            elif tool_name == "run_check":
                check_id = params.get("check_id") or params.get("checkId")
                if check_id not in {"path_exists", "file_sha256"}:
                    return {
                        "status": "blocked",
                        "detail": "check not registered; pytest/shell unsupported",
                        "operationId": operation_id,
                    }
                out = execute_profile(
                    "run_approved_check",
                    workspace_root=root,
                    params={
                        "check": check_id,
                        "path": params.get("path"),
                        "expectedSha256": params.get("expected_sha256")
                        or params.get("expectedSha256"),
                    },
                )
            elif tool_name == "ask_user":
                wait = open_action_wait(
                    self.rt.session,
                    session_id=self.rt.session_id,
                    descriptor=build_builtin_action(
                        subject=self.rt.subject,
                        operation_type="builtin.ask_user",
                        params=params,
                        scope=self.rt.scope,
                    ),
                    principal=self.rt.subject.principal,
                    run_id=self.rt.subject.run_id,
                    role_id=self.rt.subject.role_id,
                )
                answer = interrupt(
                    {
                        "kind": "builtin_ask_user",
                        "requestId": wait["requestId"],
                        "question": params.get("question"),
                    }
                )
                out = {
                    "status": "succeeded",
                    "kind": "ask_user_answer",
                    "question": params.get("question"),
                    "answer": answer,
                    "requestId": wait["requestId"],
                }
            elif tool_name == "finish_work":
                out = {
                    "status": "succeeded",
                    "kind": "finish_intent",
                    "summary": params.get("summary"),
                    "outputPaths": params.get("output_paths") or params.get("outputPaths") or [],
                    "risks": params.get("risks"),
                    "detail": "finish_intent_only_not_published",
                }
            else:
                return {"status": "denied", "detail": f"unknown tool {tool_name}"}
        except RunnerPathError as exc:
            return {
                "status": "failed",
                "errorCode": exc.code,
                "detail": exc.message,
                "operationId": operation_id,
            }
        if isinstance(out, dict):
            out = {**out, "operationId": operation_id}
        return out


def _tool_to_operation(tool_name: str) -> str:
    return {
        "list_paths": "builtin.file.list",
        "read_file": "builtin.file.read",
        "propose_write": "builtin.file.write",
        "run_check": "builtin.check.run",
        "ask_user": "builtin.ask_user",
        "finish_work": "builtin.finish_work",
    }[tool_name]


def _normalize_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    # Persist camelCase-ish canonical params for digest stability.
    if tool_name == "propose_write":
        return {
            "path": args["path"],
            "expectedOldHash": args.get("expected_old_hash") or args.get("expectedOldHash"),
            "content": args["content"],
        }
    if tool_name == "read_file":
        return {
            "path": args["path"],
            "expectedHash": args.get("expected_hash") or args.get("expectedHash"),
            "maxBytes": args.get("max_bytes") or args.get("maxBytes") or 64_000,
        }
    if tool_name == "run_check":
        return {
            "checkId": args.get("check_id") or args.get("checkId"),
            "path": args.get("path"),
            "expectedSha256": args.get("expected_sha256") or args.get("expectedSha256"),
        }
    if tool_name == "list_paths":
        return {"path": args.get("path") or "."}
    if tool_name == "ask_user":
        return {"question": args["question"], "options": args.get("options") or []}
    if tool_name == "finish_work":
        return {
            "summary": args["summary"],
            "outputPaths": args.get("output_paths") or args.get("outputPaths") or [],
            "risks": args.get("risks"),
        }
    return dict(args)


def make_broker_from_context(
    session: Session,
    *,
    repo: BuiltinRepository,
    session_id: str,
    workspace_id: str,
    workspace_root: str,
    principal: str,
    run_id: str | None,
    role_id: str | None,
    instance_id: str | None,
    attempt_id: str | None,
    generation: int | None,
    session_ref: str,
) -> BuiltinToolBroker:
    subject = resolve_tool_subject(
        principal=principal,
        workspace_id=workspace_id,
        workspace_root=workspace_root,
        run_id=run_id,
        role_id=role_id,
        instance_id=instance_id,
        attempt_id=attempt_id,
        generation=generation,
        session_ref=session_ref,
        context_kind="run" if run_id else "admin",
    )
    root = resolve_workspace_root(workspace_root)
    return BuiltinToolBroker(
        BrokerRuntime(
            session=session,
            repo=repo,
            subject=subject,
            workspace_root=root,
            session_id=session_id,
        )
    )
