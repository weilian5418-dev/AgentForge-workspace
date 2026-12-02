"""D18-04/05/06: audit drops, evidence auth, snapshot gaps, export integrity."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agentforge.contracts.evidence import EvidenceExportRequest, EvidenceRef
from agentforge.contracts.observability import CorrelationContext
from agentforge.evidence.audit import record_observation_drop
from agentforge.evidence.authorization import EvidenceAuthError, authorize_evidence_ref
from agentforge.evidence.export import download_authorized_bundle, prepare_evidence_export
from agentforge.evidence.snapshots import build_run_evidence_snapshot
from agentforge.queries.authorization import AuthenticatedPrincipal


def _principal(*scopes: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        credential_id="api_bearer",
        credential_version=1,
        actor_ref="user:test",
        scopes=frozenset(scopes),
    )


def test_observation_drop_does_not_claim_business_success() -> None:
    entry = record_observation_drop(
        reason="exporter_offline",
        component="trace",
        detail="otlp unreachable",
    )
    assert entry["reason"] == "exporter_offline"
    assert "success" not in entry


def test_hash_only_ref_forbidden() -> None:
    session = MagicMock()
    with pytest.raises(EvidenceAuthError) as exc:
        authorize_evidence_ref(
            session,
            _principal(),
            EvidenceRef(
                kind="manifest",
                id="obj_1",
                content_hash="a" * 64,
            ),
        )
    assert exc.value.code == "forbidden"


def test_deny_evidence_scope() -> None:
    session = MagicMock()
    with pytest.raises(EvidenceAuthError):
        authorize_evidence_ref(
            session,
            _principal("deny_evidence"),
            EvidenceRef(kind="run", id="run_1", run_id="run_1"),
        )


def test_completed_run_snapshot_does_not_claim_full_t0() -> None:
    run = MagicMock()
    run.id = "run_1"
    run.project_id = "proj_1"
    run.status = "completed"
    run.status_version = 3
    run.last_sequence = 2
    run.mode = "single"
    run.plan_version = 1
    run.assignment_version = 1
    run.active_generation = 1
    run.collaboration_state = "idle"

    session = MagicMock()
    session.get.return_value = run

    # scalars() chain for events/stages/etc → empty
    empty = MagicMock()
    empty.all.return_value = []
    session.scalars.return_value = empty

    page = build_run_evidence_snapshot(session, _principal(), run_id="run_1", depth=1)
    assert page.nodes
    assert any(g.code == "full_t0_not_inferred" for g in page.gaps)
    assert page.coverage in {"implemented", "integrated"}


def test_export_persists_fixed_hash_and_redacts(tmp_path: Path) -> None:
    run = MagicMock()
    run.id = "run_export"
    run.project_id = "proj_1"
    run.status = "running"
    run.status_version = 1
    run.last_sequence = 0
    run.mode = "single"
    run.plan_version = None
    run.assignment_version = None
    run.active_generation = 1
    run.collaboration_state = "idle"

    session = MagicMock()
    session.get.return_value = run
    empty = MagicMock()
    empty.all.return_value = []
    session.scalars.return_value = empty
    session.add = MagicMock()
    session.flush = MagicMock()

    view = prepare_evidence_export(
        session,
        _principal(),
        EvidenceExportRequest.model_validate({"runId": "run_export", "includeBodies": False}),
        state_dir=tmp_path,
    )
    assert view.status == "ready"
    assert view.bundle is not None
    assert view.bundle.body_permission == "metadata_only"
    assert view.download_ref == view.export_id

    downloaded, data = download_authorized_bundle(
        session,
        _principal(),
        export_id=view.export_id,
        state_dir=tmp_path,
    )
    assert downloaded.bundle is not None
    assert downloaded.bundle.manifest_hash == view.bundle.manifest_hash
    payload = json.loads(data.decode("utf-8"))
    assert "password" not in json.dumps(payload)
    # Download must not rebuild a different hash
    assert view.bundle.manifest_hash == downloaded.bundle.manifest_hash


def test_correlation_context_model_trusted_flag() -> None:
    ctx = CorrelationContext(run_id="run_1", trusted=True)
    assert ctx.trusted is True
    assert ctx.model_dump(by_alias=True)["runId"] == "run_1"
