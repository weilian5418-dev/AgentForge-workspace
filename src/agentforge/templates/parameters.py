"""Typed template parameter resolution and one-pass slot rendering."""

from __future__ import annotations

import re
from typing import Any

from agentforge.contracts.common import normalize_relative_path
from agentforge.contracts.templates import TemplateDocumentV3, TemplateParameterSpecV3
from agentforge.templates.contracts import ParameterResolutionError, ResolvedParameterSet
from agentforge.templates.limits import DEFAULT_TEMPLATE_LIMITS, TemplateLimits

_PARAM_TOKEN = re.compile(r"\{\{([^{}]+)\}\}")
_PARAM_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PATH_PARAM_ONLY = re.compile(r"^\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}$")


class ExpansionBudget:
    def __init__(self, limit_bytes: int) -> None:
        self.limit_bytes = limit_bytes
        self.used_bytes = 0

    def track(self, text: str, *, field_path: str | None = None) -> str:
        size = len(text.encode("utf-8"))
        self.used_bytes += size
        if self.used_bytes > self.limit_bytes:
            raise ParameterResolutionError(
                "parameter_expansion_budget",
                "Resolved template exceeds expansion budget",
                field_path=field_path,
            )
        return text


def track_expansion_budget(
    text: str, budget: ExpansionBudget, *, field_path: str | None = None
) -> str:
    return budget.track(text, field_path=field_path)


def validate_parameter_specs(document: TemplateDocumentV3) -> None:
    if len(document.parameters) > DEFAULT_TEMPLATE_LIMITS.max_parameters:
        raise ParameterResolutionError("parameter_limit", "Too many parameters")
    for name, spec in document.parameters.items():
        if not _PARAM_NAME.fullmatch(name):
            raise ParameterResolutionError(
                "parameter_name_invalid",
                "Parameter names must be ASCII identifiers",
                field_path=f"parameters.{name}",
            )
        # Spec constraints are enforced by TemplateParameterSpecV3; re-check type exclusivity.
        if spec.type == "relative_path" and spec.enum is not None:
            raise ParameterResolutionError(
                "parameter_invalid",
                "relative_path parameters do not support enum",
                field_path=f"parameters.{name}",
            )


def resolve_parameter_values(
    specs: dict[str, TemplateParameterSpecV3],
    supplied: dict[str, Any],
) -> ResolvedParameterSet:
    if len(supplied) > DEFAULT_TEMPLATE_LIMITS.max_parameters:
        raise ParameterResolutionError("parameter_limit", "Too many supplied parameters")
    unknown = sorted(set(supplied) - set(specs))
    if unknown:
        raise ParameterResolutionError(
            "parameter_unknown",
            f"Unknown parameters: {', '.join(unknown[:8])}",
            field_path=unknown[0],
        )

    values: dict[str, str | int | bool] = {}
    missing: list[str] = []
    for name, spec in specs.items():
        if name in supplied:
            raw = supplied[name]
            values[name] = _coerce_strict(name, spec, raw)
            continue
        if "default" in spec.model_fields_set and spec.default is not None:
            values[name] = _coerce_strict(name, spec, spec.default)
            continue
        if spec.required:
            missing.append(name)
    return ResolvedParameterSet(values=values, missing_required=missing, unused_supplied=[])


def _coerce_strict(name: str, spec: TemplateParameterSpecV3, raw: Any) -> str | int | bool:
    path = f"parameters.{name}"
    if spec.type == "boolean":
        if not isinstance(raw, bool):
            raise ParameterResolutionError(
                "parameter_type",
                "boolean parameters require a real boolean",
                field_path=path,
            )
        return raw
    if spec.type == "integer":
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ParameterResolutionError(
                "parameter_type",
                "integer parameters require a real integer",
                field_path=path,
            )
        value_int: int = raw
        if spec.minimum is not None and value_int < spec.minimum:
            raise ParameterResolutionError(
                "parameter_range", "value below minimum", field_path=path
            )
        if spec.maximum is not None and value_int > spec.maximum:
            raise ParameterResolutionError(
                "parameter_range", "value above maximum", field_path=path
            )
        return value_int
    if spec.type in ("string", "relative_path"):
        if not isinstance(raw, str):
            raise ParameterResolutionError(
                "parameter_type",
                f"{spec.type} parameters require a string",
                field_path=path,
            )
        value_str: str = raw
        if spec.type == "string":
            if spec.min_length is not None and len(value_str) < spec.min_length:
                raise ParameterResolutionError(
                    "parameter_range", "string shorter than minLength", field_path=path
                )
            if spec.max_length is not None and len(value_str) > spec.max_length:
                raise ParameterResolutionError(
                    "parameter_range", "string longer than maxLength", field_path=path
                )
            if spec.enum is not None and value_str not in spec.enum:
                raise ParameterResolutionError(
                    "parameter_enum", "value not in enum", field_path=path
                )
            return value_str
        try:
            return normalize_relative_path(value_str)
        except ValueError as exc:
            raise ParameterResolutionError(
                "parameter_path",
                "relative_path value is not a safe relative path",
                field_path=path,
            ) from exc
    raise ParameterResolutionError(
        "parameter_invalid", "unsupported parameter type", field_path=path
    )


def render_text_slot(
    text: str,
    values: dict[str, str | int | bool],
    allowed_names: set[str],
    *,
    budget: ExpansionBudget | None = None,
    field_path: str | None = None,
) -> str:
    matches = list(_PARAM_TOKEN.finditer(text))
    if not matches:
        if budget is not None:
            return budget.track(text, field_path=field_path)
        return text

    parts: list[str] = []
    cursor = 0
    for match in matches:
        parts.append(text[cursor : match.start()])
        name = match.group(1)
        if not _PARAM_NAME.fullmatch(name):
            raise ParameterResolutionError(
                "parameter_expression",
                "Only plain {{parameter_name}} slots are allowed",
                field_path=field_path,
            )
        if name not in allowed_names:
            raise ParameterResolutionError(
                "parameter_unknown",
                f"Unknown parameter in text slot: {name}",
                field_path=field_path,
            )
        if name not in values:
            raise ParameterResolutionError(
                "parameter_missing",
                f"Missing parameter value: {name}",
                field_path=field_path,
            )
        replacement = values[name]
        if isinstance(replacement, bool):
            parts.append("true" if replacement else "false")
        else:
            parts.append(str(replacement))
        cursor = match.end()
    parts.append(text[cursor:])
    rendered = "".join(parts)
    # One-pass only: values themselves must not be re-interpreted.
    if budget is not None:
        return budget.track(rendered, field_path=field_path)
    return rendered


def resolve_path_slot(
    value: str,
    values: dict[str, str | int | bool],
    specs: dict[str, TemplateParameterSpecV3],
    *,
    field_path: str | None = None,
) -> str:
    match = _PATH_PARAM_ONLY.fullmatch(value)
    if match:
        name = match.group(1)
        spec = specs.get(name)
        if spec is None:
            raise ParameterResolutionError(
                "parameter_unknown",
                f"Unknown path parameter: {name}",
                field_path=field_path,
            )
        if spec.type != "relative_path":
            raise ParameterResolutionError(
                "parameter_type",
                "Path slots may only reference relative_path parameters",
                field_path=field_path,
            )
        if name not in values or not isinstance(values[name], str):
            raise ParameterResolutionError(
                "parameter_missing",
                f"Missing relative_path parameter: {name}",
                field_path=field_path,
            )
        try:
            return normalize_relative_path(values[name])  # type: ignore[arg-type]
        except ValueError as exc:
            raise ParameterResolutionError(
                "parameter_path",
                "Resolved path is not a safe relative path",
                field_path=field_path,
            ) from exc
    if "{{" in value or "}}" in value:
        raise ParameterResolutionError(
            "parameter_path_expression",
            "Path slots cannot concatenate or nest parameter expressions",
            field_path=field_path,
        )
    try:
        return normalize_relative_path(value)
    except ValueError as exc:
        raise ParameterResolutionError(
            "parameter_path",
            "Path is not a safe relative path",
            field_path=field_path,
        ) from exc


def validate_resolved_plan_fields(
    document: TemplateDocumentV3,
    values: dict[str, str | int | bool],
    *,
    limits: TemplateLimits | None = None,
) -> TemplateDocumentV3:
    """Apply one-pass rendering to text/path slots and re-validate the document."""
    caps = limits or DEFAULT_TEMPLATE_LIMITS
    budget = ExpansionBudget(caps.max_resolved_document_bytes)
    allowed = set(document.parameters)
    if any(name not in values for name, spec in document.parameters.items() if spec.required):
        missing = [n for n, s in document.parameters.items() if s.required and n not in values]
        raise ParameterResolutionError(
            "parameter_missing",
            f"Missing required parameters: {', '.join(missing[:8])}",
        )

    data = document.model_dump(mode="json", by_alias=False, exclude_none=True)
    plan = data["plan"]
    plan["goal"] = render_text_slot(
        plan["goal"], values, allowed, budget=budget, field_path="plan.goal"
    )
    plan["constraints"] = [
        render_text_slot(item, values, allowed, budget=budget, field_path=f"plan.constraints[{i}]")
        for i, item in enumerate(plan.get("constraints") or [])
    ]
    for role in plan["roles"]:
        role["responsibilities"] = render_text_slot(
            role["responsibilities"],
            values,
            allowed,
            budget=budget,
            field_path=f"plan.roles.{role['id']}.responsibilities",
        )
        role["read_scopes"] = [
            resolve_path_slot(p, values, document.parameters, field_path="read_scopes")
            for p in role.get("read_scopes") or []
        ]
        role["write_scopes"] = [
            resolve_path_slot(p, values, document.parameters, field_path="write_scopes")
            for p in role.get("write_scopes") or []
        ]
        for scope in role["read_scopes"] + role["write_scopes"]:
            budget.track(scope, field_path="scopes")
    for wp in plan["work_packages"]:
        wp["objective"] = render_text_slot(
            wp["objective"],
            values,
            allowed,
            budget=budget,
            field_path=f"plan.workPackages.{wp['id']}.objective",
        )
        wp["read_scopes"] = [
            resolve_path_slot(p, values, document.parameters, field_path="read_scopes")
            for p in wp.get("read_scopes") or []
        ]
        wp["write_scopes"] = [
            resolve_path_slot(p, values, document.parameters, field_path="write_scopes")
            for p in wp.get("write_scopes") or []
        ]
        for scope in wp["read_scopes"] + wp["write_scopes"]:
            budget.track(scope, field_path="scopes")
        for deliverable in wp["deliverables"]:
            deliverable["relative_path"] = resolve_path_slot(
                deliverable["relative_path"],
                values,
                document.parameters,
                field_path=f"deliverables.{deliverable['id']}.relativePath",
            )
            budget.track(deliverable["relative_path"], field_path="relative_path")
            for criterion in deliverable["criteria"]:
                criterion["description"] = render_text_slot(
                    criterion["description"],
                    values,
                    allowed,
                    budget=budget,
                    field_path=f"criteria.{criterion['id']}.description",
                )
    if data.get("description"):
        data["description"] = render_text_slot(
            data["description"], values, allowed, budget=budget, field_path="description"
        )
    return TemplateDocumentV3.model_validate(data)
