"""Bounded JSON Schema compile / argument and result validation."""

from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from jsonschema.exceptions import SchemaError, ValidationError  # type: ignore[import-untyped]

from agentforge.tooling.limits import DEFAULT_TOOLING_LIMITS, ToolingLimits

_FORBIDDEN_SCHEMA_KEYS = frozenset(
    {
        "$ref",
        "$dynamicRef",
        "$recursiveRef",
        "$vocabulary",
        "$id",
        "$anchor",
        "$dynamicAnchor",
        "unevaluatedProperties",
        "unevaluatedItems",
    }
)


class SchemaBoundError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _utf8_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _walk_schema(
    node: Any,
    *,
    depth: int,
    limits: ToolingLimits,
    counters: dict[str, int],
) -> None:
    counters["nodes"] += 1
    if counters["nodes"] > limits.max_schema_nodes:
        raise SchemaBoundError("schema_too_complex", "Schema exceeds node limit")
    if depth > limits.max_schema_depth:
        raise SchemaBoundError("schema_too_deep", "Schema exceeds depth limit")
    if isinstance(node, dict):
        for key in node:
            if key in _FORBIDDEN_SCHEMA_KEYS:
                raise SchemaBoundError(
                    "schema_feature_unsupported",
                    f"Schema feature not allowed: {key}",
                )
            if key == "$defs" or key == "definitions":
                defs = node[key]
                if not isinstance(defs, dict):
                    raise SchemaBoundError("schema_invalid", f"{key} must be an object")
                if len(defs) > limits.max_schema_internal_refs:
                    raise SchemaBoundError(
                        "schema_too_many_defs",
                        "Too many internal schema definitions",
                    )
        for value in node.values():
            _walk_schema(value, depth=depth + 1, limits=limits, counters=counters)
    elif isinstance(node, list):
        for item in node:
            _walk_schema(item, depth=depth + 1, limits=limits, counters=counters)


def validate_tool_schema(
    schema: dict[str, Any],
    *,
    limits: ToolingLimits | None = None,
) -> Draft202012Validator:
    caps = limits or DEFAULT_TOOLING_LIMITS
    if not isinstance(schema, dict):
        raise SchemaBoundError("schema_invalid", "Schema must be an object")
    if _utf8_size(schema) > caps.max_schema_utf8_bytes:
        raise SchemaBoundError("schema_too_large", "Schema exceeds byte limit")
    counters = {"nodes": 0}
    _walk_schema(schema, depth=0, limits=caps, counters=counters)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise SchemaBoundError("schema_invalid", f"Invalid JSON Schema: {exc.message}") from exc
    return Draft202012Validator(schema)


def _walk_value(
    node: Any,
    *,
    depth: int,
    limits: ToolingLimits,
    counters: dict[str, int],
) -> None:
    counters["nodes"] += 1
    if counters["nodes"] > limits.max_arguments_nodes:
        raise SchemaBoundError("arguments_too_complex", "Arguments exceed node limit")
    if depth > limits.max_arguments_depth:
        raise SchemaBoundError("arguments_too_deep", "Arguments exceed depth limit")
    if isinstance(node, dict):
        if len(node) > limits.max_argument_keys and depth == 0:
            raise SchemaBoundError("arguments_too_many_keys", "Too many argument keys")
        for value in node.values():
            _walk_value(value, depth=depth + 1, limits=limits, counters=counters)
    elif isinstance(node, list):
        for item in node:
            _walk_value(item, depth=depth + 1, limits=limits, counters=counters)


def validate_arguments(
    arguments: dict[str, Any],
    input_schema: dict[str, Any],
    *,
    limits: ToolingLimits | None = None,
) -> dict[str, Any]:
    """Validate arguments against a fixed schema. No I/O, no type coercion beyond schema."""
    caps = limits or DEFAULT_TOOLING_LIMITS
    if not isinstance(arguments, dict):
        raise SchemaBoundError("arguments_invalid", "Arguments must be an object")
    if _utf8_size(arguments) > caps.max_arguments_utf8_bytes:
        raise SchemaBoundError("arguments_too_large", "Arguments exceed byte limit")
    counters = {"nodes": 0}
    _walk_value(arguments, depth=0, limits=caps, counters=counters)
    validator = validate_tool_schema(input_schema, limits=caps)
    try:
        validator.validate(arguments)
    except ValidationError as exc:
        raise SchemaBoundError(
            "arguments_schema_mismatch",
            f"Arguments do not match schema: {exc.message}",
        ) from exc
    return dict(arguments)


def validate_structured_result(
    structured: Any,
    output_schema: dict[str, Any],
    *,
    limits: ToolingLimits | None = None,
) -> Any:
    caps = limits or DEFAULT_TOOLING_LIMITS
    if _utf8_size(structured) > caps.max_operation_result_bytes:
        raise SchemaBoundError("result_too_large", "Structured result exceeds byte limit")
    validator = validate_tool_schema(output_schema, limits=caps)
    try:
        validator.validate(structured)
    except ValidationError as exc:
        raise SchemaBoundError(
            "result_schema_mismatch",
            f"Result does not match output schema: {exc.message}",
        ) from exc
    return structured
