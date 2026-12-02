"""Bounded YAML event preflight, safe load, and portable dump for templates."""

from __future__ import annotations

import math
from io import BytesIO, StringIO
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.events import (
    AliasEvent,
    DocumentEndEvent,
    DocumentStartEvent,
    MappingEndEvent,
    MappingStartEvent,
    ScalarEvent,
    SequenceEndEvent,
    SequenceStartEvent,
    StreamEndEvent,
    StreamStartEvent,
)

from agentforge.templates.contracts import TemplateYamlError
from agentforge.templates.limits import DEFAULT_TEMPLATE_LIMITS, TemplateLimits


def _new_safe_yaml() -> YAML:
    yaml = YAML(typ="safe", pure=True)
    yaml.version = (1, 2)
    yaml.allow_duplicate_keys = False
    yaml.default_flow_style = False
    return yaml


def _reject_explicit_tag(event: Any) -> None:
    tag = getattr(event, "tag", None)
    implicit = getattr(event, "implicit", None)
    if tag is None:
        return
    if isinstance(event, ScalarEvent):
        # Explicit tags set implicit to (False, False); reject all of them.
        if implicit == (False, False):
            raise TemplateYamlError("yaml_explicit_tag", "Explicit YAML tags are not allowed")
        return
    if isinstance(event, MappingStartEvent | SequenceStartEvent) and implicit is False:
        raise TemplateYamlError("yaml_explicit_tag", "Explicit YAML tags are not allowed")


def preflight_yaml_events(raw: bytes, limits: TemplateLimits | None = None) -> None:
    """Scan YAML events before construction. Rejects aliases/anchors/tags/merge/budgets."""
    caps = limits or DEFAULT_TEMPLATE_LIMITS
    if len(raw) > caps.max_yaml_bytes:
        raise TemplateYamlError("yaml_too_large", "YAML exceeds byte limit")
    if b"\x00" in raw:
        raise TemplateYamlError("yaml_nul", "NUL bytes are not allowed")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TemplateYamlError("yaml_encoding", "YAML must be strict UTF-8") from exc
    if text.startswith("\ufeff"):
        raise TemplateYamlError("yaml_bom", "UTF-8 BOM is not allowed")

    yaml = _new_safe_yaml()
    depth = 0
    nodes = 0
    documents = 0
    expecting_key = False
    containers: list[str] = []

    try:
        for event in yaml.parse(StringIO(text)):
            if isinstance(event, StreamStartEvent | StreamEndEvent | DocumentEndEvent):
                continue
            if isinstance(event, DocumentStartEvent):
                documents += 1
                if documents > 1:
                    raise TemplateYamlError(
                        "yaml_multi_document", "Only a single YAML document is allowed"
                    )
                continue
            if isinstance(event, AliasEvent):
                raise TemplateYamlError("yaml_alias", "YAML aliases are not allowed")
            if getattr(event, "anchor", None) is not None:
                raise TemplateYamlError("yaml_anchor", "YAML anchors are not allowed")
            _reject_explicit_tag(event)

            if isinstance(event, MappingStartEvent):
                if expecting_key:
                    raise TemplateYamlError(
                        "yaml_complex_key", "Complex YAML mapping keys are not allowed"
                    )
                nodes += 1
                depth += 1
                if depth > caps.max_depth:
                    raise TemplateYamlError("yaml_depth", "YAML nesting exceeds depth limit")
                if nodes > caps.max_nodes:
                    raise TemplateYamlError("yaml_nodes", "YAML node count exceeds limit")
                containers.append("map")
                expecting_key = True
                continue
            if isinstance(event, SequenceStartEvent):
                if expecting_key:
                    raise TemplateYamlError(
                        "yaml_complex_key", "Complex YAML mapping keys are not allowed"
                    )
                nodes += 1
                depth += 1
                if depth > caps.max_depth:
                    raise TemplateYamlError("yaml_depth", "YAML nesting exceeds depth limit")
                if nodes > caps.max_nodes:
                    raise TemplateYamlError("yaml_nodes", "YAML node count exceeds limit")
                containers.append("seq")
                expecting_key = False
                continue
            if isinstance(event, MappingEndEvent | SequenceEndEvent):
                depth -= 1
                if containers:
                    containers.pop()
                if containers and containers[-1] == "map":
                    expecting_key = True
                else:
                    expecting_key = False
                continue
            if isinstance(event, ScalarEvent):
                value = event.value if isinstance(event.value, str) else ""
                if len(value.encode("utf-8")) > caps.max_scalar_bytes:
                    raise TemplateYamlError("yaml_scalar", "YAML scalar exceeds byte limit")
                nodes += 1
                if nodes > caps.max_nodes:
                    raise TemplateYamlError("yaml_nodes", "YAML node count exceeds limit")
                if expecting_key:
                    if value == "<<":
                        raise TemplateYamlError("yaml_merge_key", "YAML merge keys are not allowed")
                    expecting_key = False
                elif containers and containers[-1] == "map":
                    expecting_key = True
                continue
            raise TemplateYamlError("yaml_unsupported_event", "Unsupported YAML event")
    except TemplateYamlError:
        raise
    except Exception as exc:
        raise TemplateYamlError("yaml_parse_invalid", "YAML event preflight failed") from exc

    if documents != 1:
        raise TemplateYamlError("yaml_document_count", "Exactly one YAML document is required")


def _assert_json_tree(value: Any, *, depth: int, limits: TemplateLimits, path: str = "$") -> None:
    if depth > limits.max_depth:
        raise TemplateYamlError(
            "yaml_depth", "Loaded document exceeds depth limit", field_path=path
        )
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TemplateYamlError(
                    "yaml_non_string_key",
                    "Mapping keys must be strings",
                    field_path=path,
                )
            if key == "<<":
                raise TemplateYamlError(
                    "yaml_merge_key", "YAML merge keys are not allowed", field_path=path
                )
            _assert_json_tree(item, depth=depth + 1, limits=limits, path=f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _assert_json_tree(item, depth=depth + 1, limits=limits, path=f"{path}[{index}]")
        return
    if isinstance(value, bool | int | str) or value is None:
        if isinstance(value, str) and len(value.encode("utf-8")) > limits.max_scalar_bytes:
            raise TemplateYamlError(
                "yaml_scalar", "Loaded scalar exceeds byte limit", field_path=path
            )
        return
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise TemplateYamlError(
                "yaml_nonfinite", "NaN/Infinity are not allowed", field_path=path
            )
        raise TemplateYamlError(
            "yaml_float", "Floating-point scalars are not allowed", field_path=path
        )
    raise TemplateYamlError(
        "yaml_unsupported_type",
        "Only JSON object/array/string/int/bool/null values are allowed",
        field_path=path,
    )


def load_strict_document(raw: bytes, limits: TemplateLimits | None = None) -> dict[str, Any]:
    """Preflight events, safe-load, then require a pure JSON-compatible mapping."""
    caps = limits or DEFAULT_TEMPLATE_LIMITS
    preflight_yaml_events(raw, caps)
    text = raw.decode("utf-8")
    yaml = _new_safe_yaml()
    try:
        loaded = yaml.load(StringIO(text))
    except TemplateYamlError:
        raise
    except Exception as exc:
        raise TemplateYamlError("yaml_parse_invalid", "YAML safe load failed") from exc
    if not isinstance(loaded, dict):
        raise TemplateYamlError("yaml_root_mapping", "Template root must be a mapping")
    _assert_json_tree(loaded, depth=1, limits=caps)
    return loaded


def dump_portable_yaml(document: dict[str, Any], limits: TemplateLimits | None = None) -> bytes:
    """Serialize a JSON-compatible mapping to UTF-8 YAML without aliases."""
    caps = limits or DEFAULT_TEMPLATE_LIMITS
    _assert_json_tree(document, depth=1, limits=caps)
    yaml = _new_safe_yaml()
    stream = StringIO()
    yaml.dump(document, stream)
    raw = stream.getvalue().encode("utf-8")
    if len(raw) > caps.max_yaml_bytes:
        raise TemplateYamlError("yaml_too_large", "Serialized YAML exceeds byte limit")
    return raw


def parse_template_bytes(raw: bytes, limits: TemplateLimits | None = None) -> dict[str, Any]:
    """Public in-process parse entry used by tests and the helper worker."""
    return load_strict_document(raw, limits)


def read_bounded_bytes(stream: Any, max_bytes: int) -> bytes:
    """Read at most max_bytes+1 to detect overflow without trusting Content-Length."""
    buf = BytesIO()
    remaining = max_bytes + 1
    while remaining > 0:
        chunk = stream.read(min(65_536, remaining))
        if not chunk:
            break
        buf.write(chunk)
        remaining -= len(chunk)
    data = buf.getvalue()
    if len(data) > max_bytes:
        raise TemplateYamlError("yaml_too_large", "Input exceeds byte limit")
    return data
