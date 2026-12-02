from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentforge.contracts.templates import TemplateDocumentV3
from agentforge.templates.contracts import ParameterResolutionError
from agentforge.templates.parameters import (
    ExpansionBudget,
    render_text_slot,
    resolve_parameter_values,
    resolve_path_slot,
    validate_parameter_specs,
    validate_resolved_plan_fields,
)
from agentforge.templates.yaml_codec import load_strict_document

SAMPLES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


def _doc() -> TemplateDocumentV3:
    return TemplateDocumentV3.model_validate(
        load_strict_document((SAMPLES / "python-fix-review.v3.yaml").read_bytes())
    )


def test_resolve_and_render_sample() -> None:
    doc = _doc()
    validate_parameter_specs(doc)
    values = json.loads((SAMPLES / "parameters.environment-a.json").read_text(encoding="utf-8"))
    resolved = resolve_parameter_values(doc.parameters, values)
    assert resolved.missing_required == []
    out = validate_resolved_plan_fields(doc, resolved.values)
    assert "normalize_version" in out.plan.goal
    assert out.plan.work_packages[0].deliverables[0].relative_path == "src/version.py"
    assert "{{" not in out.plan.goal


def test_bool_and_int_strict() -> None:
    doc = _doc()
    specs = {
        "flag": doc.parameters["task_goal"].model_copy(
            update={"type": "boolean", "required": True}
        ),
        "count": doc.parameters["task_goal"].model_copy(
            update={
                "type": "integer",
                "required": True,
                "max_length": None,
                "min_length": None,
            }
        ),
    }
    # Rebuild clean specs to avoid leftover string constraints.
    from agentforge.contracts.templates import TemplateParameterSpecV3

    specs = {
        "flag": TemplateParameterSpecV3(type="boolean", required=True),
        "count": TemplateParameterSpecV3(type="integer", required=True, minimum=1, maximum=10),
    }
    with pytest.raises(ParameterResolutionError) as exc:
        resolve_parameter_values(specs, {"flag": "false", "count": 2})
    assert exc.value.code == "parameter_type"
    with pytest.raises(ParameterResolutionError):
        resolve_parameter_values(specs, {"flag": True, "count": "2"})
    with pytest.raises(ParameterResolutionError):
        resolve_parameter_values(specs, {"flag": True, "count": True})
    ok = resolve_parameter_values(specs, {"flag": False, "count": 3})
    assert ok.values == {"flag": False, "count": 3}


def test_unknown_and_missing_parameters() -> None:
    doc = _doc()
    with pytest.raises(ParameterResolutionError) as exc:
        resolve_parameter_values(doc.parameters, {"task_goal": "x", "nope": "y"})
    assert exc.value.code == "parameter_unknown"
    resolved = resolve_parameter_values(doc.parameters, {"task_goal": "only"})
    assert "source_dir" in resolved.missing_required


def test_rejects_nested_expressions_and_filters() -> None:
    values = {"task_goal": "hello"}
    with pytest.raises(ParameterResolutionError) as exc:
        render_text_slot("{{task_goal|upper}}", values, {"task_goal"})
    assert exc.value.code == "parameter_expression"
    with pytest.raises(ParameterResolutionError):
        render_text_slot("{{task_goal.extra}}", values, {"task_goal"})
    # Parameter values are not re-expanded.
    nested = render_text_slot("{{task_goal}}", {"task_goal": "{{other}}"}, {"task_goal", "other"})
    assert nested == "{{other}}"


def test_path_slot_rules() -> None:
    from agentforge.contracts.templates import TemplateParameterSpecV3

    specs = {
        "source_dir": TemplateParameterSpecV3(type="relative_path", required=True),
        "task_goal": TemplateParameterSpecV3(type="string", required=True),
    }
    values: dict[str, str | int | bool] = {"source_dir": "src/", "task_goal": "x"}
    assert resolve_path_slot("{{source_dir}}", values, specs) == "src/"
    assert resolve_path_slot("tests/", values, specs) == "tests/"
    with pytest.raises(ParameterResolutionError) as exc:
        resolve_path_slot("{{task_goal}}", values, specs)
    assert exc.value.code == "parameter_type"
    with pytest.raises(ParameterResolutionError):
        resolve_path_slot("src/{{source_dir}}", values, specs)
    with pytest.raises(ParameterResolutionError):
        resolve_path_slot("../secret", values, specs)


def test_expansion_budget() -> None:
    budget = ExpansionBudget(32)
    render_text_slot("a" * 16, {}, set(), budget=budget)
    with pytest.raises(ParameterResolutionError) as exc:
        render_text_slot("b" * 32, {}, set(), budget=budget)
    assert exc.value.code == "parameter_expansion_budget"
