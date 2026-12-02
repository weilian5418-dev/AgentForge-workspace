from __future__ import annotations

from pathlib import Path

from agentforge.templates.contracts import detect_template_version
from agentforge.templates.migration import (
    propose_v1_migration,
    propose_v2_migration,
    validate_migration_result,
)
from agentforge.templates.yaml_codec import load_strict_document

SAMPLES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


def test_detect_versions() -> None:
    v1 = load_strict_document((SAMPLES / "legacy-v1.yaml").read_bytes())
    v2 = load_strict_document((SAMPLES / "legacy-v2.yaml").read_bytes())
    v3 = load_strict_document((SAMPLES / "python-fix-review.v3.yaml").read_bytes())
    assert detect_template_version(v1) == "1"
    assert detect_template_version(v2) == "2"
    assert detect_template_version(v3) == "3"
    assert detect_template_version({"schemaVersion": "9"}) == "unsupported"


def test_v1_migration_keeps_gaps() -> None:
    raw = load_strict_document((SAMPLES / "legacy-v1.yaml").read_bytes())
    proposal = propose_v1_migration(raw)
    assert proposal.kind == "template_migration_proposal_v1"
    assert proposal.source_schema_version == "1"
    assert proposal.proposed_document.get("kind") == "template_migration_proposal_v1"
    assert any(g.reason_code == "roles_required" for g in proposal.gaps)
    remaining = validate_migration_result(proposal)
    assert any(g.reason_code == "roles_required" for g in remaining)


def test_v2_migration_forces_assignment() -> None:
    raw = load_strict_document((SAMPLES / "legacy-v2.yaml").read_bytes())
    proposal = propose_v2_migration(raw)
    assert proposal.source_schema_version == "2"
    assert proposal.proposed_document["legacyAssignmentsRequired"] is False
    assert any(g.reason_code == "assignment_forced" for g in proposal.gaps)
    assert any(g.reason_code == "artifact_contracts_required" for g in proposal.gaps)
    # Empty deliverables keep the proposal non-importable.
    remaining = validate_migration_result(proposal)
    assert any(g.reason_code == "artifact_contracts_required" for g in remaining)


def test_migration_proposal_is_not_v3_document_kind_for_import_guard() -> None:
    raw = load_strict_document((SAMPLES / "legacy-v2.yaml").read_bytes())
    proposal = propose_v2_migration(raw)
    # Import path must look at kind / gaps — proposal embeds schemaVersion 3 draft with kind marker.
    assert proposal.proposed_document["kind"] == "template_migration_proposal_v1"
    assert "sessionRef" not in proposal.proposed_document
    assert "grantId" not in proposal.proposed_document
