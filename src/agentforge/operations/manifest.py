"""Backup ciphertext / inventory manifest helpers (D19-08 / D19-10)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agentforge.contracts.backup import BackupInventory, BackupSnapshotView


class ManifestError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def write_inventory_manifest(path: Path, inventory: BackupInventory) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = inventory.model_dump(mode="json", by_alias=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    lowered = text.lower()
    for banned in ("begin private", '"password"', '"api_token"'):
        if banned in lowered:
            raise ManifestError("secret_in_manifest", f"refusing secret material: {banned}")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return digest


def verify_ciphertext_manifest(
    *,
    manifest_path: Path,
    expected_hash: str | None = None,
    shard_paths: list[Path] | None = None,
) -> dict[str, Any]:
    if not manifest_path.is_file():
        raise ManifestError("missing_manifest", str(manifest_path))
    raw = manifest_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected_hash and digest != expected_hash:
        raise ManifestError("hash_mismatch", f"manifest hash {digest} != {expected_hash}")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestError("corrupt_manifest", "manifest is not valid JSON") from exc
    if not isinstance(data, dict):
        raise ManifestError("corrupt_manifest", "manifest root must be object")
    shards = shard_paths or []
    missing = [str(p) for p in shards if not p.is_file()]
    if missing:
        raise ManifestError("missing_shards", f"missing shards: {missing[:5]}")
    # Truncation / partial directory: require declared file count if present
    declared = data.get("files") or data.get("shards") or []
    if isinstance(declared, list) and shards and len(declared) != len(shards):
        raise ManifestError(
            "shard_count_mismatch",
            f"declared={len(declared)} present={len(shards)}",
        )
    return {"ok": True, "manifestHash": digest, "keys": sorted(data.keys())}


def snapshot_cannot_be_latest_good(view: BackupSnapshotView) -> bool:
    return view.partial or view.status in {"partial", "failed", "unavailable"} or not view.verified
