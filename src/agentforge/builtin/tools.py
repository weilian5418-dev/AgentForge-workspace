"""Model-visible BrokerTools — propose only; never execute side effects (D17-07)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field


class ListPathsArgs(BaseModel):
    path: str = Field(default=".", min_length=1, max_length=512)


class ReadFileArgs(BaseModel):
    path: str = Field(min_length=1, max_length=512)
    expected_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    max_bytes: int = Field(default=64_000, ge=1, le=64_000)


class ProposeWriteArgs(BaseModel):
    path: str = Field(min_length=1, max_length=512)
    expected_old_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    content: str = Field(min_length=0, max_length=16_384)


class RunCheckArgs(BaseModel):
    check_id: str = Field(min_length=1, max_length=128)
    path: str | None = Field(default=None, max_length=512)
    expected_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class AskUserArgs(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    options: list[str] = Field(default_factory=list, max_length=8)


class FinishWorkArgs(BaseModel):
    summary: str = Field(min_length=1, max_length=4000)
    output_paths: list[str] = Field(default_factory=list, max_length=32)
    risks: str | None = Field(default=None, max_length=2000)


TOOLSET_VERSION = "builtin-restricted-v1"

REGISTERED_TOOL_NAMES = (
    "list_paths",
    "read_file",
    "propose_write",
    "run_check",
    "ask_user",
    "finish_work",
)


def build_registered_toolset(
    *,
    broker_call: Callable[[str, dict[str, Any]], str],
) -> list[Any]:
    """Build LangChain StructuredTools that only forward to the trusted broker."""
    from langchain_core.tools import StructuredTool

    def _wrap(name: str, description: str, schema: type[BaseModel]) -> Any:
        def _run(**kwargs: Any) -> str:
            return broker_call(name, kwargs)

        return StructuredTool.from_function(
            func=_run,
            name=name,
            description=description,
            args_schema=schema,
        )

    return [
        _wrap(
            "list_paths",
            "List bounded paths under the current role workspace. Does not leave the workspace.",
            ListPathsArgs,
        ),
        _wrap(
            "read_file",
            "Request an authorized bounded read of a current-role file.",
            ReadFileArgs,
        ),
        _wrap(
            "propose_write",
            "Request an authorized atomic write. This does not approve or execute the write.",
            ProposeWriteArgs,
        ),
        _wrap(
            "run_check",
            "Run a registered check profile only (path_exists|file_sha256). No shell.",
            RunCheckArgs,
        ),
        _wrap(
            "ask_user",
            "Ask the user a bounded structured question. Text replies are not approvals.",
            AskUserArgs,
        ),
        _wrap(
            "finish_work",
            "Propose that work is ready for platform submission. Does not publish or accept.",
            FinishWorkArgs,
        ),
    ]


def tool_definitions_for_gateway() -> list[dict[str, Any]]:
    """OpenAI-style tool defs derived from registered schemas."""
    mapping = {
        "list_paths": (ListPathsArgs, "List bounded paths under the current role workspace."),
        "read_file": (ReadFileArgs, "Request an authorized bounded read of a current-role file."),
        "propose_write": (
            ProposeWriteArgs,
            "Request an authorized atomic write. Does not approve or execute.",
        ),
        "run_check": (RunCheckArgs, "Run a registered check profile only. No shell."),
        "ask_user": (AskUserArgs, "Ask the user a bounded structured question."),
        "finish_work": (
            FinishWorkArgs,
            "Propose work ready for platform submission. Does not publish.",
        ),
    }
    out: list[dict[str, Any]] = []
    for name, (schema, desc) in mapping.items():
        out.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": desc,
                    # Pydantic v2 BaseModel API; mypy sees the metaclass without the method.
                    "parameters": schema.model_json_schema(),  # type: ignore[attr-defined]
                },
            }
        )
    return out


def toolset_snapshot_hash() -> str:
    import hashlib
    import json

    defs = tool_definitions_for_gateway()
    canonical = json.dumps(defs, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
