"""Full-module live reference registry (D18-15)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.lifecycle import ReferenceCoverage


@dataclass
class ReferenceHit:
    object_hash: str
    source_module: str
    source_id: str
    relation: str = "references"


Collector = Callable[[Session], list[ReferenceHit]]


@dataclass
class ReferenceProviderRegistry:
    providers: dict[str, Collector] = field(default_factory=dict)
    required_modules: set[str] = field(default_factory=set)

    def register(self, module: str, collector: Collector, *, required: bool = True) -> None:
        self.providers[module] = collector
        if required:
            self.required_modules.add(module)

    def collect_live_roots(self, session: Session) -> tuple[set[str], ReferenceCoverage, list[str]]:
        missing = [m for m in sorted(self.required_modules) if m not in self.providers]
        if missing:
            return set(), "incomplete", missing
        hashes: set[str] = set()
        errors: list[str] = []
        for module, collector in self.providers.items():
            try:
                for hit in collector(session):
                    if hit.object_hash and len(hit.object_hash) == 64:
                        hashes.add(hit.object_hash)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{module}:{type(exc).__name__}")
        if errors:
            return hashes, "incomplete", errors
        return hashes, "complete", []


def _artifact_refs(session: Session) -> list[ReferenceHit]:
    from agentforge.storage.models import (
        ArtifactCandidateRow,
        ArtifactPublicationRow,
        GitDirtySnapshotRow,
        GitIntegrationRow,
        GitWorkspaceSnapshotRow,
    )

    hits: list[ReferenceHit] = []
    for candidate in session.scalars(select(ArtifactCandidateRow)).all():
        hits.append(
            ReferenceHit(candidate.content_hash, "artifacts.candidates", candidate.id, "candidate")
        )
    for publication in session.scalars(select(ArtifactPublicationRow)).all():
        hits.append(
            ReferenceHit(
                publication.content_hash,
                "artifacts.publications",
                publication.id,
                "publication",
            )
        )
    for dirty in session.scalars(select(GitDirtySnapshotRow)).all():
        hits.append(ReferenceHit(dirty.content_hash, "git.dirty", dirty.id, "dirty_snapshot"))
    for workspace in session.scalars(select(GitWorkspaceSnapshotRow)).all():
        hits.append(
            ReferenceHit(
                workspace.content_hash, "git.workspace", workspace.id, "workspace_snapshot"
            )
        )
    for integration in session.scalars(select(GitIntegrationRow)).all():
        if integration.content_hash:
            hits.append(
                ReferenceHit(
                    integration.content_hash, "git.integration", integration.id, "integration"
                )
            )
    return hits


def _delivery_refs(session: Session) -> list[ReferenceHit]:
    from agentforge.storage.models import DeliveryManifestRow

    hits: list[ReferenceHit] = []
    for row in session.scalars(select(DeliveryManifestRow)).all():
        if row.manifest_hash and len(row.manifest_hash) == 64:
            hits.append(ReferenceHit(row.manifest_hash, "delivery.manifest", row.id, "manifest"))
        if row.payload_ref and len(row.payload_ref) == 64:
            hits.append(ReferenceHit(row.payload_ref, "delivery.payload", row.id, "payload"))
    return hits


def _stage_candidate_refs(session: Session) -> list[ReferenceHit]:
    from agentforge.storage.models import CandidateSetRow

    hits: list[ReferenceHit] = []
    for row in session.scalars(select(CandidateSetRow)).all():
        if row.manifest_hash and len(row.manifest_hash) == 64:
            hits.append(
                ReferenceHit(
                    row.manifest_hash, "stages.candidate_set", row.id, "candidate_manifest"
                )
            )
        for member in row.members or []:
            if isinstance(member, dict):
                h = member.get("contentHash") or member.get("content_hash")
                if isinstance(h, str) and len(h) == 64:
                    hits.append(ReferenceHit(h, "stages.candidate_member", row.id, "member"))
    return hits


def _evidence_bundle_refs(session: Session) -> list[ReferenceHit]:
    from agentforge.storage.models import EvidenceBundleRow

    hits: list[ReferenceHit] = []
    for row in session.scalars(select(EvidenceBundleRow)).all():
        if row.manifest_hash and len(row.manifest_hash) == 64:
            hits.append(ReferenceHit(row.manifest_hash, "evidence.bundle", row.id, "bundle"))
    return hits


def _pin_refs(session: Session) -> list[ReferenceHit]:
    from agentforge.storage import models as storage_models

    row_cls = getattr(storage_models, "ResourcePinRow", None)
    if row_cls is None:
        return []
    hits: list[ReferenceHit] = []
    pin_rows: Any = session.scalars(select(row_cls)).all()
    for pin in pin_rows:
        for item in pin.roots_json or []:
            if isinstance(item, dict):
                h = item.get("objectHash") or item.get("object_hash")
                if isinstance(h, str) and len(h) == 64:
                    hits.append(ReferenceHit(h, "lifecycle.pin", pin.id, pin.pin_kind))
    return hits


def build_default_reference_registry() -> ReferenceProviderRegistry:
    registry = ReferenceProviderRegistry()
    registry.register("artifacts", _artifact_refs, required=True)
    registry.register("delivery", _delivery_refs, required=True)
    registry.register("stages", _stage_candidate_refs, required=True)
    registry.register("evidence", _evidence_bundle_refs, required=True)
    registry.register("pins", _pin_refs, required=True)
    # Optional modules — required=False so absence doesn't block if not enabled,
    # but physical sweep still needs coverage complete from required set.
    return registry


def validate_reference_coverage(registry: ReferenceProviderRegistry) -> dict[str, Any]:
    missing = sorted(registry.required_modules - set(registry.providers))
    return {
        "coverage": "incomplete" if missing else "complete",
        "missingProviders": missing,
        "registered": sorted(registry.providers),
        "physicalSweepAllowed": not missing,
    }


def expand_manifest_refs(manifest: dict[str, Any]) -> list[str]:
    """Strict schema refs only — do not guess hashes from arbitrary strings."""
    found: list[str] = []
    for key in ("objectHash", "contentHash", "manifestHash", "payloadRef", "treeHash"):
        value = manifest.get(key)
        if (
            isinstance(value, str)
            and len(value) == 64
            and all(c in "0123456789abcdef" for c in value)
        ):
            found.append(value)
    for item in manifest.get("objects") or []:
        if isinstance(item, dict):
            found.extend(expand_manifest_refs(item))
    return found


DEFAULT_REFERENCE_REGISTRY = build_default_reference_registry()
