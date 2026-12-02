"""Catalog probe persistence helpers and binding activation (no network here)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from agentforge.tooling.names import ToolNameError, detect_name_collisions, validate_original_name
from agentforge.tooling.repository import ToolingRepository, ToolingRepositoryError
from agentforge.tooling.schemas import SchemaBoundError, validate_tool_schema


class CatalogError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_tool_definition(definition: dict[str, Any]) -> dict[str, Any]:
    try:
        name = validate_original_name(
            str(definition.get("originalName") or definition.get("name") or "")
        )
    except ToolNameError as exc:
        raise CatalogError(exc.code, exc.message) from exc
    input_schema = definition.get("inputSchema") or {}
    if not isinstance(input_schema, dict):
        raise CatalogError("schema_invalid", "inputSchema must be an object")
    try:
        validate_tool_schema(input_schema)
        output = definition.get("outputSchema")
        if output is not None:
            if not isinstance(output, dict):
                raise CatalogError("schema_invalid", "outputSchema must be an object")
            validate_tool_schema(output)
    except SchemaBoundError as exc:
        raise CatalogError(exc.code, exc.message) from exc
    definition_hash = definition.get("definitionHash")
    if not isinstance(definition_hash, str) or len(definition_hash) != 64:
        raise CatalogError("definition_hash_missing", "definitionHash is required")
    return {
        "originalName": name,
        "displayName": str(definition.get("displayName") or name),
        "description": definition.get("description"),
        "inputSchema": input_schema,
        "outputSchema": definition.get("outputSchema"),
        "annotations": dict(definition.get("annotations") or {}),
        "definitionHash": definition_hash,
    }


def compute_catalog_hash(definitions: list[dict[str, Any]]) -> str:
    payload = [
        {"name": d["originalName"], "hash": d["definitionHash"]}
        for d in (validate_tool_definition(d) for d in definitions)
    ]
    payload.sort(key=lambda x: x["name"])
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def save_probe_catalog(
    session: Session,
    *,
    server_id: str,
    config_version: int,
    protocol_version: str,
    definitions: list[dict[str, Any]],
    catalog_hash: str,
    probe_operation_id: str | None,
    now: datetime,
) -> Any:
    validated = [validate_tool_definition(d) for d in definitions]
    collisions = detect_name_collisions([d["originalName"] for d in validated])
    if collisions:
        raise CatalogError("tool_name_collision", f"Duplicate tools: {', '.join(collisions)}")
    actual = compute_catalog_hash(validated)
    if actual != catalog_hash:
        raise CatalogError("catalog_hash_mismatch", "Catalog hash does not match definitions")
    repo = ToolingRepository(session)
    try:
        return repo.save_catalog_snapshot(
            server_id=server_id,
            config_version=config_version,
            catalog_hash=catalog_hash,
            protocol_version=protocol_version,
            definitions=validated,
            probe_operation_id=probe_operation_id,
            now=now,
            status="pending_review",
        )
    except ToolingRepositoryError as exc:
        raise CatalogError(exc.code, exc.message) from exc


def activate_bindings(
    session: Session,
    *,
    server_id: str,
    snapshot_id: str,
    expected_catalog_hash: str,
    tools: list[dict[str, Any]],
    activated_by: str,
    now: datetime,
) -> list[Any]:
    repo = ToolingRepository(session)
    from agentforge.storage.models import McpCatalogSnapshotRow

    snap = session.get(McpCatalogSnapshotRow, snapshot_id)
    if snap is None or snap.server_id != server_id:
        raise CatalogError("snapshot_not_found", "Catalog snapshot not found")
    if snap.catalog_hash != expected_catalog_hash:
        raise CatalogError("catalog_stale", "expectedCatalogHash does not match snapshot")
    by_name = {
        str(d.get("originalName")): d for d in (snap.definitions_json or []) if isinstance(d, dict)
    }
    rows = []
    for item in tools:
        name = str(item["original_name"] if "original_name" in item else item["originalName"])
        definition_hash = str(
            item["definition_hash"] if "definition_hash" in item else item["definitionHash"]
        )
        effect = str(item["effect_class"] if "effect_class" in item else item["effectClass"])
        found = by_name.get(name)
        if found is None or found.get("definitionHash") != definition_hash:
            raise CatalogError(
                "tool_not_in_catalog",
                f"Tool {name}@{definition_hash[:8]} not in fixed catalog",
            )
        # Annotations never authorize — effect_class must come from local policy item.
        if effect not in {"read", "reversible_write", "external_write", "unknown"}:
            raise CatalogError("invalid_effect_class", f"Invalid effectClass: {effect}")
        row = repo.activate_binding(
            server_id=server_id,
            snapshot_id=snapshot_id,
            original_name=name,
            definition_hash=definition_hash,
            effect_class=effect,
            activated_by=activated_by,
            now=now,
            max_cost=item.get("max_cost") or item.get("maxCost"),
            currency=item.get("currency"),
            verified_free=bool(item.get("verified_free") or item.get("verifiedFree") or False),
        )
        rows.append(row)
    snap.status = "active"
    from agentforge.storage.models import McpServerRow

    server = session.get(McpServerRow, server_id)
    if server is not None:
        server.catalog_status = "active"
        server.updated_at = now
    return rows


def invalidate_catalog(session: Session, *, snapshot_id: str, now: datetime) -> None:
    from sqlalchemy import update

    from agentforge.storage.models import McpCatalogSnapshotRow, McpToolBindingRow

    snap = session.get(McpCatalogSnapshotRow, snapshot_id)
    if snap is None:
        raise CatalogError("snapshot_not_found", "Catalog snapshot not found")
    snap.status = "stale"
    session.execute(
        update(McpToolBindingRow)
        .where(McpToolBindingRow.snapshot_id == snapshot_id)
        .values(active=False)
    )
    _ = now
