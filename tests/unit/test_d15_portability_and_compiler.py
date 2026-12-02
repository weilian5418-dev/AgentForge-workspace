from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentforge.contracts.templates import TemplateDocumentV3
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.templates.authorization import TargetContext
from agentforge.templates.bindings import build_logical_id_map, hash_bindings, resolve_input_slots
from agentforge.templates.compiler import compile_template_for_target, validate_requirements
from agentforge.templates.contracts import TemplateYamlError
from agentforge.templates.parameters import resolve_parameter_values, validate_resolved_plan_fields
from agentforge.templates.policies import resolve_policy_requirements
from agentforge.templates.portability import require_portable_document, validate_portable_document
from agentforge.templates.yaml_codec import load_strict_document

SAMPLES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


def _resolved_doc() -> TemplateDocumentV3:
    doc = TemplateDocumentV3.model_validate(
        load_strict_document((SAMPLES / "python-fix-review.v3.yaml").read_bytes())
    )
    values = json.loads((SAMPLES / "parameters.environment-a.json").read_text(encoding="utf-8"))
    resolved = resolve_parameter_values(doc.parameters, values)
    return validate_resolved_plan_fields(doc, resolved.values)


def _target() -> TargetContext:
    run = SimpleNamespace(
        id="run_test_1",
        project_id="proj_1",
        status="planning",
        status_version=1,
        plan_version=None,
        baseline_id="base_1",
        input_refs=["in_1"],
    )
    project = SimpleNamespace(id="proj_1", directory_grant_id="grant_1", grant_status="active")
    principal = AuthenticatedPrincipal(
        credential_id="api_bearer",
        credential_version=1,
        actor_ref="user:test",
    )
    return TargetContext(
        run=run,  # type: ignore[arg-type]
        project=project,  # type: ignore[arg-type]
        principal=principal,
        grant_id="grant_1",
        grant_version=1,
        baseline_id="base_1",
        input_ids=("in_1",),
        directory_identity="dir_abc",
    )


def test_portability_accepts_sample() -> None:
    doc = _resolved_doc()
    assert validate_portable_document(doc) == []
    require_portable_document(doc)


def test_portability_rejects_forbidden_nested_fields() -> None:
    doc = _resolved_doc()
    data = doc.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["plan"]["workPackages"][0]["sessionRef"] = "sess_x"
    # pydantic forbids unknown fields on re-validate; walk raw mapping instead
    from agentforge.templates.contracts import TemplateParseIssue
    from agentforge.templates.portability import _walk_forbidden

    issues: list[TemplateParseIssue] = []
    _walk_forbidden(data, path="$", issues=issues)
    assert any(i.code == "portable_forbidden_field" for i in issues)


def test_unknown_policy_rejected() -> None:
    with pytest.raises(TemplateYamlError) as exc:
        resolve_policy_requirements("totally_open")
    assert exc.value.code == "unknown_policy_key"


def test_compile_sample_is_deterministic() -> None:
    doc = _resolved_doc()
    target = _target()
    params = json.loads((SAMPLES / "parameters.environment-a.json").read_text(encoding="utf-8"))
    p_hash, b_hash = hash_bindings(params, {})
    id_map = build_logical_id_map(
        doc,
        target=target,
        parameters_hash=p_hash,
        bindings_hash=b_hash,
        template_content_hash="a" * 64,
    )
    first = compile_template_for_target(doc, target, id_map)
    second = compile_template_for_target(doc, target, id_map)
    assert first.spec.model_dump(mode="json") == second.spec.model_dump(mode="json")
    assert first.spec.baseline_id == "base_1"
    assert first.spec.input_ids == ["in_1"]
    assert first.report.status in {"valid", "needs_input", "blocked", "invalid"}
    # Sample uses registered sha256_presence + python_pytest.
    assert not any(i.code == "validator_unregistered" for i in first.report.issues)


def test_validate_requirements_unknown_validator() -> None:
    doc = _resolved_doc()
    data = doc.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["plan"]["workPackages"][0]["deliverables"][0]["validators"][0]["id"] = (
        "not_a_real_validator"
    )
    broken = TemplateDocumentV3.model_validate(data)
    issues = validate_requirements(broken)
    assert any(i.code == "validator_unregistered" for i in issues)


def test_input_slot_binding_must_belong_to_run() -> None:
    doc = _resolved_doc()
    data = doc.model_dump(mode="json", by_alias=False, exclude_none=True)
    data["input_slots"] = {"src": {"type": "artifact", "required": True}}
    data["plan"]["work_packages"][0]["input_slots"] = ["src"]
    with_slots = TemplateDocumentV3.model_validate(data)
    target = _target()
    with pytest.raises(TemplateYamlError) as exc:
        resolve_input_slots(with_slots, target, {"src": "foreign_input"})
    assert exc.value.code == "input_not_authorized"
    assert resolve_input_slots(with_slots, target, {"src": "in_1"}) == {"src": "in_1"}
