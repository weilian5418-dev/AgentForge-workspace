"""Engineering / schema / wheel verification helpers (D20-05)."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any


class ArtifactCheckError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


_SECRET_NAME_FRAGMENTS = (".env", "credential", "api-token", ".agentforge", "secret")


def compare_schema_sets(
    *,
    expected_dir: Path,
    actual_dir: Path,
) -> dict[str, Any]:
    """Compare exported schema file sets — includes detecting untracked extras."""
    if not expected_dir.is_dir():
        raise ArtifactCheckError("expected_missing", str(expected_dir))
    if not actual_dir.is_dir():
        raise ArtifactCheckError("actual_missing", str(actual_dir))

    def _index(root: Path) -> dict[str, str]:
        out: dict[str, str] = {}
        for path in sorted(root.rglob("*.json")):
            rel = path.relative_to(root).as_posix()
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        return out

    exp = _index(expected_dir)
    act = _index(actual_dir)
    missing = sorted(set(exp) - set(act))
    extra = sorted(set(act) - set(exp))
    changed = sorted(k for k in set(exp) & set(act) if exp[k] != act[k])
    return {
        "ok": not missing and not extra and not changed,
        "missing": missing,
        "extra": extra,
        "changed": changed,
        "expectedCount": len(exp),
        "actualCount": len(act),
        "note": "untracked new schema files must appear in expected export set",
    }


def verify_wheel_contents(wheel_path: Path) -> dict[str, Any]:
    if not wheel_path.is_file():
        raise ArtifactCheckError("wheel_missing", str(wheel_path))
    banned: list[str] = []
    with zipfile.ZipFile(wheel_path, "r") as zf:
        for name in zf.namelist():
            lower = name.lower()
            if any(frag in lower for frag in _SECRET_NAME_FRAGMENTS):
                banned.append(name)
            # Reject embedding state dirs
            if "/.agentforge/" in lower or lower.endswith(".env"):
                banned.append(name)
    digest = hashlib.sha256(wheel_path.read_bytes()).hexdigest()
    return {
        "ok": len(banned) == 0,
        "sha256": digest,
        "bannedEntries": banned,
        "note": "wheel must not embed secrets or .agentforge state",
    }


def collect_engineering_results(
    *,
    pytest_exit_code: int | None = None,
    tests_collected: int | None = None,
    collection_error: bool = False,
    schema_compare: dict[str, Any] | None = None,
    wheel_check: dict[str, Any] | None = None,
    mypy_ok: bool | None = None,
    ruff_ok: bool | None = None,
) -> dict[str, Any]:
    blockers: list[str] = []
    if collection_error:
        blockers.append("collection_error")
    if tests_collected == 0:
        blockers.append("no_tests_collected")
    if pytest_exit_code not in (None, 0):
        # pytest NO_TESTS_COLLECTED is typically 5
        if pytest_exit_code == 5:
            blockers.append("no_tests_collected")
        else:
            blockers.append(f"pytest_exit_{pytest_exit_code}")
    if schema_compare is not None and not schema_compare.get("ok"):
        blockers.append("schema_set_mismatch")
    if wheel_check is not None and not wheel_check.get("ok"):
        blockers.append("wheel_contents_forbidden")
    if mypy_ok is False:
        blockers.append("mypy_failed")
    if ruff_ok is False:
        blockers.append("ruff_failed")
    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "lanes": {
            "offlineMechanism": "required",
            "realDatabase": "separate_lane",
            "realDualProduct": "separate_lane",
            "note": "offline CI must not claim integration/product lanes",
        },
    }


def write_schema_manifest(path: Path, schema_dir: Path) -> str:
    files = sorted(p.relative_to(schema_dir).as_posix() for p in schema_dir.rglob("*.json"))
    payload = {"files": files, "count": len(files)}
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode()).hexdigest()
