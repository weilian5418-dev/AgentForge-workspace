from __future__ import annotations

from pathlib import Path

import pytest

from agentforge.templates.contracts import TemplateYamlError
from agentforge.templates.limits import TemplateLimits
from agentforge.templates.parse_worker import parse_in_helper
from agentforge.templates.yaml_codec import load_strict_document, preflight_yaml_events

SAMPLES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


def test_valid_sample_loads() -> None:
    raw = (SAMPLES / "python-fix-review.v3.yaml").read_bytes()
    doc = load_strict_document(raw)
    assert doc["schemaVersion"] == "3"
    assert doc["name"].startswith("Python")


def test_alias_rejected() -> None:
    raw = (SAMPLES / "malicious-alias.yaml").read_bytes()
    with pytest.raises(TemplateYamlError) as exc:
        load_strict_document(raw)
    assert exc.value.code in {"yaml_alias", "yaml_anchor"}


def test_explicit_tag_rejected() -> None:
    raw = (SAMPLES / "malicious-tag.yaml").read_bytes()
    with pytest.raises(TemplateYamlError) as exc:
        load_strict_document(raw)
    assert exc.value.code == "yaml_explicit_tag"


def test_duplicate_key_rejected() -> None:
    raw = (SAMPLES / "duplicate-key.yaml").read_bytes()
    with pytest.raises(TemplateYamlError):
        load_strict_document(raw)


def test_merge_key_rejected() -> None:
    raw = b'schemaVersion: "3"\nname: x\n<<: {a: 1}\n'
    with pytest.raises(TemplateYamlError) as exc:
        preflight_yaml_events(raw)
    assert exc.value.code == "yaml_merge_key"


def test_multi_document_rejected() -> None:
    raw = b"a: 1\n---\nb: 2\n"
    with pytest.raises(TemplateYamlError) as exc:
        preflight_yaml_events(raw)
    assert exc.value.code == "yaml_multi_document"


def test_non_string_key_rejected_after_load() -> None:
    raw = b"1: value\n"
    with pytest.raises(TemplateYamlError) as exc:
        load_strict_document(raw)
    assert exc.value.code == "yaml_non_string_key"


def test_float_rejected() -> None:
    raw = b'schemaVersion: "3"\nname: x\nscore: 1.5\n'
    with pytest.raises(TemplateYamlError) as exc:
        load_strict_document(raw)
    assert exc.value.code == "yaml_float"


def test_nul_and_oversize_rejected() -> None:
    with pytest.raises(TemplateYamlError) as exc:
        preflight_yaml_events(b"a: \x00\n")
    assert exc.value.code == "yaml_nul"
    limits = TemplateLimits(max_yaml_bytes=16)
    with pytest.raises(TemplateYamlError) as exc2:
        preflight_yaml_events(b"a: " + (b"x" * 64), limits)
    assert exc2.value.code == "yaml_too_large"


def test_depth_limit() -> None:
    nested = "a: " + ("{b: " * 30) + "1" + ("}" * 30) + "\n"
    limits = TemplateLimits(max_depth=8)
    with pytest.raises(TemplateYamlError) as exc:
        preflight_yaml_events(nested.encode("utf-8"), limits)
    assert exc.value.code == "yaml_depth"


def test_parse_in_helper_roundtrip() -> None:
    raw = (SAMPLES / "python-fix-review.v3.yaml").read_bytes()
    doc = parse_in_helper(raw)
    assert doc["schemaVersion"] == "3"


def test_parse_in_helper_rejects_alias() -> None:
    raw = (SAMPLES / "malicious-alias.yaml").read_bytes()
    with pytest.raises(TemplateYamlError):
        parse_in_helper(raw)
