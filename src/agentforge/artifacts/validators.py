"""Trusted ValidatorRegistry — Agent self-reported pass is never enough (D06/D13)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Protocol

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.documents import BASELINE_COMPAT_VALIDATOR_IDS, validator_key
from agentforge.document_artifacts.registry import (
    default_document_profiles,
    validate_document_config,
)
from agentforge.document_artifacts.reports import map_status_for_legacy_report, outcome_to_evidence


@dataclass(frozen=True)
class ValidatorSpec:
    validator_id: str
    version: str
    description: str


@dataclass
class ValidatorOutcome:
    status: str  # passed | failed | not_run | blocked
    message: str
    evidence_refs: list[str]
    config_hash: str | None = None
    finding_set_hash: str | None = None
    coverage_hash: str | None = None


class Validator(Protocol):
    spec: ValidatorSpec

    def run(
        self,
        *,
        store: ArtifactStore,
        content_hash: str,
        meta: dict[str, Any],
    ) -> ValidatorOutcome: ...


class Sha256PresenceValidator:
    spec = ValidatorSpec(
        validator_id="sha256_presence",
        version="1",
        description="Object exists in immutable store and matches content hash",
    )

    def run(
        self,
        *,
        store: ArtifactStore,
        content_hash: str,
        meta: dict[str, Any],
    ) -> ValidatorOutcome:
        _ = meta
        if not store.has(content_hash):
            return ValidatorOutcome("failed", "object missing from store", [])
        try:
            data = store.get_bytes(content_hash)
        except Exception as exc:  # noqa: BLE001
            return ValidatorOutcome("failed", f"read failed: {type(exc).__name__}", [])
        digest = hashlib.sha256(data).hexdigest()
        if digest != content_hash:
            return ValidatorOutcome("failed", "hash mismatch", [])
        return ValidatorOutcome(
            "passed",
            "content hash verified",
            [f"content:{content_hash}"],
        )


class Utf8TextValidator:
    spec = ValidatorSpec(
        validator_id="utf8_text",
        version="1",
        description="Content is valid UTF-8 text",
    )

    def run(
        self,
        *,
        store: ArtifactStore,
        content_hash: str,
        meta: dict[str, Any],
    ) -> ValidatorOutcome:
        _ = meta
        if not store.has(content_hash):
            return ValidatorOutcome("not_run", "object missing; cannot validate", [])
        data = store.get_bytes(content_hash)
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return ValidatorOutcome("failed", "not valid utf-8", [f"content:{content_hash}"])
        return ValidatorOutcome("passed", "utf-8 ok", [f"content:{content_hash}"])


def _from_document_outcome(outcome: Any, config_hash: str) -> ValidatorOutcome:
    from agentforge.document_artifacts.reports import coverage_hash, finding_set_hash

    status = map_status_for_legacy_report(outcome.status)
    return ValidatorOutcome(
        status=status,
        message=outcome.message,
        evidence_refs=outcome_to_evidence(outcome),
        config_hash=config_hash,
        finding_set_hash=finding_set_hash(outcome),
        coverage_hash=coverage_hash(outcome),
    )


class DocumentProfileValidator:
    """Registered document profile validators."""

    def __init__(self, validator_id: str, version: str, description: str) -> None:
        self.spec = ValidatorSpec(
            validator_id=validator_id,
            version=version,
            description=description,
        )

    def validate_config(
        self,
        config: dict[str, Any],
        *,
        artifact_kind: str | None = None,
    ) -> tuple[dict[str, Any], str]:
        return validate_document_config(
            self.spec.validator_id,
            self.spec.version,
            config,
            artifact_kind=artifact_kind,
        )

    def run(
        self,
        *,
        store: ArtifactStore,
        content_hash: str,
        meta: dict[str, Any],
    ) -> ValidatorOutcome:
        kind = meta.get("kind")
        config = dict(meta.get("config") or {})
        try:
            canonical, config_hash = self.validate_config(
                config,
                artifact_kind=str(kind) if kind is not None else None,
            )
        except (KeyError, ValueError) as exc:
            return ValidatorOutcome("failed", f"config rejected: {exc}", [])

        if not store.has(content_hash):
            return ValidatorOutcome("not_run", "object missing; cannot validate", [], config_hash)

        data = store.get_bytes(content_hash)
        source_path = str(meta.get("relativePath") or meta.get("sourcePath") or "document")
        bundle = meta.get("bundle")
        vid = self.spec.validator_id

        if vid == "markdown_structure":
            from agentforge.contracts.documents import MarkdownStructureConfig
            from agentforge.document_artifacts.markdown_checks import (
                check_markdown_structure_config,
            )

            outcome = check_markdown_structure_config(
                data,
                MarkdownStructureConfig.model_validate(canonical),
                source_path=source_path,
            )
            return _from_document_outcome(outcome, config_hash)

        if vid == "markdown_resources":
            from agentforge.contracts.documents import MarkdownResourcesConfig
            from agentforge.document_artifacts.markdown_resources import check_markdown_resources

            if bundle is None:
                return ValidatorOutcome(
                    "not_run",
                    "markdown_resources requires a DocumentBundle in meta",
                    [],
                    config_hash,
                )
            outcome = check_markdown_resources(
                data,
                bundle,
                MarkdownResourcesConfig.model_validate(canonical),
                source_path=source_path,
            )
            return _from_document_outcome(outcome, config_hash)

        if vid == "markdown_sources":
            from agentforge.contracts.documents import MarkdownSourcesConfig
            from agentforge.document_artifacts.markdown_resources import check_markdown_sources

            if bundle is None:
                return ValidatorOutcome(
                    "not_run",
                    "markdown_sources requires a DocumentBundle in meta",
                    [],
                    config_hash,
                )
            outcome = check_markdown_sources(
                bundle,
                MarkdownSourcesConfig.model_validate(canonical),
                store=store,
            )
            return _from_document_outcome(outcome, config_hash)

        if vid == "pptx_package":
            from agentforge.contracts.documents import PptxPackageConfig
            from agentforge.document_artifacts.pptx_checks import check_pptx_package

            outcome = check_pptx_package(data, PptxPackageConfig.model_validate(canonical))
            return _from_document_outcome(outcome, config_hash)

        if vid == "pptx_content":
            from agentforge.contracts.documents import PptxContentConfig
            from agentforge.document_artifacts.pptx_checks import check_pptx_content

            outcome = check_pptx_content(data, PptxContentConfig.model_validate(canonical))
            return _from_document_outcome(outcome, config_hash)

        if vid == "pptx_render":
            from agentforge.document_artifacts.render_profiles import probe_host_renderer

            probe = probe_host_renderer()
            render_report = meta.get("renderReport")
            if render_report is None:
                if not probe.available:
                    return ValidatorOutcome(
                        "not_run",
                        f"renderer unavailable ({probe.detail})",
                        [],
                        config_hash,
                    )
                # Tool is available — stage/worker must supply a persisted report (R05).
                return ValidatorOutcome(
                    "not_run",
                    "pptx_render requires persisted renderReport from "
                    "DocumentArtifactService.request_and_render",
                    [],
                    config_hash,
                )
            status = getattr(render_report, "status", None)
            source_hash = getattr(render_report, "source_hash", None)
            page_set = getattr(render_report, "page_set_hash", None)
            pages = list(getattr(render_report, "pages", None) or [])
            if source_hash != content_hash:
                return ValidatorOutcome(
                    "failed",
                    "renderReport sourceHash does not match candidate contentHash",
                    [],
                    config_hash,
                )
            if status != "succeeded":
                return ValidatorOutcome(
                    "failed" if status == "failed" else "not_run",
                    getattr(render_report, "message", None) or f"render status={status}",
                    [f"render:{getattr(render_report, 'operation_id', '')}"],
                    config_hash,
                )
            if not pages or not page_set:
                return ValidatorOutcome(
                    "failed",
                    "renderReport missing pageSet/pages evidence",
                    [f"render:{getattr(render_report, 'operation_id', '')}"],
                    config_hash,
                )
            return ValidatorOutcome(
                "passed",
                "render evidence bound to candidate",
                [
                    f"render:{getattr(render_report, 'operation_id', '')}",
                    f"pageSet:{page_set}",
                    f"profile:{getattr(render_report, 'render_profile_hash', '')}",
                ],
                config_hash,
            )

        if vid == "pptx_layout":
            render_report = meta.get("renderReport")
            if render_report is None:
                return ValidatorOutcome(
                    "not_run",
                    "pptx_layout requires renderReport in meta",
                    [],
                    config_hash,
                )
            from agentforge.contracts.documents import PptxLayoutConfig
            from agentforge.document_artifacts.layout import check_render_layout

            outcome = check_render_layout(
                render_report,
                store,
                PptxLayoutConfig.model_validate(canonical),
            )
            return _from_document_outcome(outcome, config_hash)

        return ValidatorOutcome(
            "not_run",
            f"{validator_key(self.spec.validator_id, self.spec.version)} registered; "
            "document check execution is not available in this build stage",
            [],
            config_hash,
        )


class ValidatorRegistry:
    def __init__(self) -> None:
        self._validators: dict[tuple[str, str], Validator] = {}

    def register(self, validator: Validator) -> None:
        key = (validator.spec.validator_id, validator.spec.version)
        if key in self._validators:
            raise ValueError(f"validator already registered: {validator_key(key[0], key[1])}")
        self._validators[key] = validator

    def get(self, validator_id: str, version: str | None = None) -> Validator:
        if version is not None:
            key = (validator_id, version)
            if key not in self._validators:
                raise KeyError(validator_key(validator_id, version))
            return self._validators[key]
        matches = [item for (vid, _), item in self._validators.items() if vid == validator_id]
        if len(matches) != 1:
            raise KeyError(
                f"{validator_id} requires an explicit version ({len(matches)} registered versions)"
            )
        if validator_id not in BASELINE_COMPAT_VALIDATOR_IDS:
            raise KeyError(
                f"{validator_id} requires an explicit version; "
                "ID-only lookup is limited to baseline compatibility profiles"
            )
        return matches[0]

    def list_ids(self) -> list[str]:
        return sorted({validator_id for validator_id, _ in self._validators})

    def list_keys(self) -> list[tuple[str, str]]:
        return sorted(self._validators)


def default_registry() -> ValidatorRegistry:
    registry = ValidatorRegistry()
    registry.register(Sha256PresenceValidator())
    registry.register(Utf8TextValidator())
    for profile in default_document_profiles().values():
        registry.register(
            DocumentProfileValidator(
                profile.validator_id,
                profile.version,
                profile.description,
            )
        )
    return registry
