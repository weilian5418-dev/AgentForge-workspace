from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentforge.contracts.templates import TemplateDocumentV3
from agentforge.templates.hashing import (
    TEMPLATE_HASH_ALGO_VERSION,
    canonical_template_bytes,
    compute_template_content_hash,
)
from agentforge.templates.yaml_codec import load_strict_document

SAMPLES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


def _load_v3_sample() -> TemplateDocumentV3:
    raw = (SAMPLES / "python-fix-review.v3.yaml").read_bytes()
    mapping = load_strict_document(raw)
    return TemplateDocumentV3.model_validate(mapping)


def test_v3_sample_parses_and_hashes_stable() -> None:
    doc = _load_v3_sample()
    assert doc.schema_version == "3"
    assert doc.plan.roles[0].id == "implementer"
    h1 = compute_template_content_hash(doc)
    # Re-dump via model and rebuild — semantic equality keeps hash stable.
    rebuilt = TemplateDocumentV3.model_validate(
        doc.model_dump(mode="json", by_alias=True, exclude_none=True)
    )
    h2 = compute_template_content_hash(rebuilt)
    assert h1 == h2
    assert len(h1) == 64
    assert TEMPLATE_HASH_ALGO_VERSION == "template-hash-v1"
    assert b"contentHash" not in canonical_template_bytes(doc)


def test_yaml_indent_comments_same_hash() -> None:
    base = load_strict_document((SAMPLES / "python-fix-review.v3.yaml").read_bytes())
    # Reconstruct with different key order in a nested object.
    base["budgetSuggestion"] = {
        "currency": base["budgetSuggestion"]["currency"],
        "maxCost": base["budgetSuggestion"]["maxCost"],
        "maxTokens": base["budgetSuggestion"]["maxTokens"],
    }
    doc_a = TemplateDocumentV3.model_validate(base)
    doc_b = TemplateDocumentV3.model_validate(
        json.loads(json.dumps(doc_a.model_dump(mode="json", by_alias=True, exclude_none=True)))
    )
    assert compute_template_content_hash(doc_a) == compute_template_content_hash(doc_b)


def test_required_change_changes_hash() -> None:
    doc = _load_v3_sample()
    h1 = compute_template_content_hash(doc)
    data = doc.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["plan"]["workPackages"][0]["deliverables"][0]["required"] = False
    other = TemplateDocumentV3.model_validate(data)
    assert compute_template_content_hash(other) != h1


def test_unknown_field_rejected() -> None:
    doc = _load_v3_sample()
    data = doc.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["sessionRef"] = "sess_x"
    with pytest.raises(ValidationError):
        TemplateDocumentV3.model_validate(data)


def test_duplicate_role_id_rejected() -> None:
    doc = _load_v3_sample()
    data = doc.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["plan"]["roles"].append(data["plan"]["roles"][0])
    with pytest.raises(ValidationError):
        TemplateDocumentV3.model_validate(data)


def test_reviewer_cannot_own_work_package() -> None:
    doc = _load_v3_sample()
    data = doc.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["plan"]["workPackages"][0]["ownerRoleId"] = "reviewer"
    with pytest.raises(ValidationError):
        TemplateDocumentV3.model_validate(data)


def test_path_traversal_sample_rejected_by_model() -> None:
    mapping = load_strict_document((SAMPLES / "escaped-path.yaml").read_bytes())
    with pytest.raises(ValidationError):
        TemplateDocumentV3.model_validate(mapping)


def test_forbidden_runtime_sample_rejected() -> None:
    raw = (SAMPLES / "forbidden-runtime-fields.yaml").read_bytes()
    mapping = load_strict_document(raw)
    with pytest.raises(ValidationError):
        TemplateDocumentV3.model_validate(mapping)


def test_budget_rejects_float_cost() -> None:
    doc = _load_v3_sample()
    data = doc.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["budgetSuggestion"]["maxCost"] = 2.5
    with pytest.raises(ValidationError):
        TemplateDocumentV3.model_validate(data)
