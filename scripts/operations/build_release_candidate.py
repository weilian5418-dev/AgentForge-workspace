"""Trusted entry to assemble a ReleaseManifest inventory (D19-02).

Does not run untrusted build backends or pip-install at runtime.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agentforge.contracts.operations import ReleaseArtifact
from agentforge.operations.packaging import (
    build_dependency_inventory,
    build_release_candidate,
    write_manifest,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build release candidate manifest inventory")
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--package-version", required=True)
    parser.add_argument("--target-alembic-revision", required=True)
    parser.add_argument("--artifact", action="append", default=[], help="path=sha256 pairs")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source-commit")
    parser.add_argument("--source-dirty", action="store_true")
    parser.add_argument("--source-archive-hash")
    args = parser.parse_args(argv)

    artifacts: list[ReleaseArtifact] = []
    for item in args.artifact:
        if "=" not in item:
            print(f"artifact must be path=sha256: {item}", file=sys.stderr)
            return 2
        filename, digest = item.split("=", 1)
        artifacts.append(
            ReleaseArtifact(filename=filename, sha256=digest, kind="wheel")  # type: ignore[arg-type]
        )

    inventory = build_dependency_inventory()
    manifest = build_release_candidate(
        release_id=args.release_id,
        package_version=args.package_version,
        target_alembic_revision=args.target_alembic_revision,
        artifacts=artifacts,
        source_commit=args.source_commit,
        source_dirty=args.source_dirty,
        source_archive_hash=args.source_archive_hash,
        lockfile_hash=inventory.get("lockfileHash"),
    )
    write_manifest(args.out, manifest)
    print(json.dumps({"ok": True, "out": str(args.out), "inventory": inventory}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
