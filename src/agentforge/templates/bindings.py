"""Resolve template logical IDs/scopes/inputs against the current target run."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from agentforge.contracts.common import normalize_relative_path
from agentforge.contracts.templates import TemplateDocumentV3
from agentforge.templates.authorization import TargetContext
from agentforge.templates.contracts import ParameterResolutionError, TemplateYamlError


@dataclass(frozen=True, slots=True)
class LogicalIdMap:
    roles: dict[str, str]
    stages: dict[str, str]
    work_packages: dict[str, str]
    artifacts: dict[str, str]
    seed: str


def _stable_id(prefix: str, seed: str, logical: str) -> str:
    digest = hashlib.sha256(f"{seed}:{prefix}:{logical}".encode()).hexdigest()[:20]
    return f"{prefix}_{digest}"


def build_logical_id_map(
    document: TemplateDocumentV3,
    *,
    target: TargetContext,
    parameters_hash: str,
    bindings_hash: str,
    template_content_hash: str,
) -> LogicalIdMap:
    seed_payload = {
        "runId": target.run.id,
        "templateHash": template_content_hash,
        "parametersHash": parameters_hash,
        "bindingsHash": bindings_hash,
    }
    seed = hashlib.sha256(
        json.dumps(seed_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    roles = {role.id: _stable_id("role", seed, role.id) for role in document.plan.roles}
    stages = {stage.id: _stable_id("stage", seed, stage.id) for stage in document.plan.stages}
    work_packages = {wp.id: _stable_id("wp", seed, wp.id) for wp in document.plan.work_packages}
    artifacts: dict[str, str] = {}
    for wp in document.plan.work_packages:
        for deliverable in wp.deliverables:
            key = f"{wp.id}:{deliverable.id}"
            artifacts[key] = _stable_id("art", seed, key)
    return LogicalIdMap(
        roles=roles,
        stages=stages,
        work_packages=work_packages,
        artifacts=artifacts,
        seed=seed,
    )


def resolve_input_slots(
    document: TemplateDocumentV3,
    target: TargetContext,
    supplied_bindings: dict[str, str],
) -> dict[str, str]:
    """Map logical input slot names → current Run input IDs only."""
    allowed = set(target.input_ids)
    resolved: dict[str, str] = {}
    for name, slot in document.input_slots.items():
        if name not in supplied_bindings:
            if slot.required:
                raise ParameterResolutionError(
                    "input_slot_missing",
                    f"Required input slot not bound: {name}",
                    field_path=f"inputSlots.{name}",
                )
            continue
        input_id = supplied_bindings[name]
        if input_id not in allowed:
            raise TemplateYamlError(
                "input_not_authorized",
                "Input binding is not part of the current run inputs",
                field_path=f"inputSlots.{name}",
            )
        resolved[name] = input_id
    unknown = sorted(set(supplied_bindings) - set(document.input_slots))
    if unknown:
        raise TemplateYamlError(
            "input_slot_unknown",
            f"Unknown input slots: {', '.join(unknown[:8])}",
            field_path=unknown[0],
        )
    return resolved


def resolve_scope_requests(
    scopes: list[str],
    *,
    field_path: str,
) -> list[str]:
    """Normalize relative scope requests; grant intersection happens at apply/authorize time."""
    out: list[str] = []
    for scope in scopes:
        try:
            out.append(normalize_relative_path(scope))
        except ValueError as exc:
            raise TemplateYamlError(
                "scope_invalid",
                "Scope must be a relative path within the authorized workspace",
                field_path=field_path,
            ) from exc
    return out


def hash_bindings(parameters: dict[str, Any], input_bindings: dict[str, str]) -> tuple[str, str]:
    parameters_hash = hashlib.sha256(
        json.dumps(parameters, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
    ).hexdigest()
    binding_hash = hashlib.sha256(
        json.dumps(
            input_bindings, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()
    return parameters_hash, binding_hash
