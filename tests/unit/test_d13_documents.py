"""D13-01/02: document contracts, versioned registry, and DocumentBundle."""

from __future__ import annotations

import hashlib

import pytest
from pydantic import ValidationError

from agentforge.artifacts.store import ArtifactStore
from agentforge.artifacts.validators import default_registry
from agentforge.contracts.documents import (
    MARKDOWN_STRUCTURE,
    DocumentBundle,
    DocumentFinding,
    MarkdownRequirements,
    MarkdownStructureConfig,
    PptxRequirements,
    SourceRef,
    validator_key,
)
from agentforge.document_artifacts.bundle import (
    BundleBuildError,
    BundleFileInput,
    build_document_bundle,
    resolve_within_bundle,
)
from agentforge.document_artifacts.registry import (
    canonical_config_hash,
    profile_for,
    validate_document_config,
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_validator_registry_requires_version_for_document_profiles() -> None:
    registry = default_registry()
    assert "markdown_structure" in registry.list_ids()
    assert MARKDOWN_STRUCTURE in registry.list_keys()
    with pytest.raises(KeyError, match="requires an explicit version"):
        registry.get("markdown_structure")
    validator = registry.get("markdown_structure", "1")
    assert validator.spec.version == "1"
    # Baseline compatibility still allows ID-only lookup.
    assert registry.get("sha256_presence").spec.validator_id == "sha256_presence"


def test_document_config_rejected_and_hash_stable() -> None:
    canonical, digest = validate_document_config(
        "markdown_structure",
        "1",
        {
            "schemaVersion": "1",
            "requiredSections": ["概述", "实施步骤"],
            "minimumSectionCharacters": 20,
            "allowRawHtml": False,
        },
        artifact_kind="markdown",
    )
    assert canonical["requiredSections"] == ["概述", "实施步骤"]
    assert digest == canonical_config_hash(canonical)
    again, digest2 = validate_document_config(
        "markdown_structure",
        "1",
        {
            "allowRawHtml": False,
            "minimumSectionCharacters": 20,
            "requiredSections": ["概述", "实施步骤"],
            "schemaVersion": "1",
        },
        artifact_kind="markdown",
    )
    assert digest2 == digest
    assert again == canonical
    with pytest.raises(ValueError, match="does not apply"):
        validate_document_config(
            "markdown_structure",
            "1",
            {
                "schemaVersion": "1",
                "requiredSections": ["概述"],
            },
            artifact_kind="pptx",
        )
    with pytest.raises(ValueError, match="invalid document validator config"):
        validate_document_config(
            "markdown_structure",
            "1",
            {"schemaVersion": "1", "requiredSections": []},
        )
    with pytest.raises(KeyError):
        profile_for("markdown_structure", "99")


def test_requirements_and_finding_guards() -> None:
    MarkdownRequirements.model_validate(
        {
            "requiredSections": [
                {"criterionId": "doc.sections", "heading": "概述"},
            ]
        }
    )
    with pytest.raises(ValidationError):
        MarkdownRequirements.model_validate(
            {
                "requiredSections": [
                    {"criterionId": "a", "heading": "A"},
                    {"criterionId": "a", "heading": "B"},
                ]
            }
        )
    with pytest.raises(ValidationError):
        PptxRequirements.model_validate(
            {
                "minSlides": 5,
                "maxSlides": 2,
                "permittedFeaturesProfile": "pptx-safe-v1",
            }
        )
    with pytest.raises(ValidationError, match="shell"):
        DocumentFinding.model_validate(
            {
                "code": "x",
                "severity": "error",
                "criterionId": "c1",
                "location": {"kind": "markdown", "relativePath": "docs/a.md", "line": 1},
                "message": "bad",
                "suggestedRepair": "rm -rf /",
            }
        )


def test_build_bundle_path_escape_and_auth(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "store")
    entry = "# 概述\n\nbody\n".encode()
    asset = b"png-bytes"
    entry_hash = store.put_bytes(entry)
    asset_hash = store.put_bytes(asset)
    foreign = store.put_bytes(b"other-project")

    allowed = {entry_hash, asset_hash}

    def authorize(project_id: str, content_hash: str) -> bool:
        return project_id == "proj_1" and content_hash in allowed

    bundle = build_document_bundle(
        store=store,
        project_id="proj_1",
        run_id="run_1",
        entry_candidate_id="cand_1",
        entry_content_hash=entry_hash,
        entry_relative_path="docs/guide.md",
        contract_hash=_sha(b"contract"),
        approved_scopes=["docs/"],
        files=[
            BundleFileInput("docs/guide.md", entry_hash, "text/markdown"),
            BundleFileInput("docs/assets/a.png", asset_hash, "image/png"),
        ],
        authorize_object=authorize,
    )
    assert isinstance(bundle, DocumentBundle)
    assert bundle.entry_relative_path == "docs/guide.md"
    assert len(bundle.files) == 2
    again = build_document_bundle(
        store=store,
        project_id="proj_1",
        run_id="run_1",
        entry_candidate_id="cand_1",
        entry_content_hash=entry_hash,
        entry_relative_path="docs/guide.md",
        contract_hash=_sha(b"contract"),
        approved_scopes=["docs/"],
        files=[
            BundleFileInput("docs/guide.md", entry_hash, "text/markdown"),
            BundleFileInput("docs/assets/a.png", asset_hash, "image/png"),
        ],
        authorize_object=authorize,
    )
    assert again.bundle_hash == bundle.bundle_hash

    known = {f.relative_path for f in bundle.files}
    assert resolve_within_bundle("docs/guide.md", "assets/a.png", known) == "docs/assets/a.png"
    with pytest.raises(BundleBuildError) as esc:
        resolve_within_bundle("docs/guide.md", "../../etc/passwd", known)
    assert esc.value.code == "path_escape"

    with pytest.raises(BundleBuildError) as denied:
        build_document_bundle(
            store=store,
            project_id="proj_1",
            run_id="run_1",
            entry_candidate_id="cand_1",
            entry_content_hash=entry_hash,
            entry_relative_path="docs/guide.md",
            contract_hash=_sha(b"contract"),
            approved_scopes=["docs/"],
            files=[
                BundleFileInput("docs/guide.md", entry_hash, "text/markdown"),
                BundleFileInput("docs/secret.bin", foreign, "application/octet-stream"),
            ],
            authorize_object=authorize,
        )
    assert denied.value.code == "object_unauthorized"

    with pytest.raises(BundleBuildError) as scope:
        build_document_bundle(
            store=store,
            project_id="proj_1",
            run_id="run_1",
            entry_candidate_id="cand_1",
            entry_content_hash=entry_hash,
            entry_relative_path="docs/guide.md",
            contract_hash=_sha(b"contract"),
            approved_scopes=["docs/guide.md"],
            files=[
                BundleFileInput("docs/guide.md", entry_hash, "text/markdown"),
                BundleFileInput("docs/assets/a.png", asset_hash, "image/png"),
            ],
            authorize_object=authorize,
        )
    assert scope.value.code == "scope_denied"


def test_source_ref_cross_project_rejected(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "store")
    entry_hash = store.put_bytes(b"# title\n")
    source_hash = store.put_bytes(b"source body")
    with pytest.raises(BundleBuildError) as exc:
        build_document_bundle(
            store=store,
            project_id="proj_1",
            run_id="run_1",
            entry_candidate_id="cand_1",
            entry_content_hash=entry_hash,
            entry_relative_path="docs/a.md",
            contract_hash=_sha(b"c"),
            approved_scopes=["docs/"],
            files=[BundleFileInput("docs/a.md", entry_hash, "text/markdown")],
            source_refs=[
                SourceRef.model_validate(
                    {
                        "sourceId": "src_1",
                        "kind": "workspace_file",
                        "projectId": "proj_other",
                        "contentHash": source_hash,
                        "extractorVersion": "1",
                        "readAuthorizationRef": "auth_1",
                        "relativePath": "src/a.py",
                    }
                )
            ],
            authorize_object=lambda _p, _h: True,
        )
    assert exc.value.code == "cross_project_source"


def test_markdown_structure_config_model() -> None:
    cfg = MarkdownStructureConfig.model_validate(
        {
            "schemaVersion": "1",
            "requiredSections": ["概述", "验证结果"],
        }
    )
    assert cfg.allow_raw_html is False
    assert validator_key("markdown_structure", "1") == "markdown_structure@1"
