"""Unit tests for grant-scoped delivery export writes."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from agentforge.filesystem.access import (
    ProjectFilesystem,
    ProjectFilesystemError,
    compute_directory_identity,
)


def _fs(tmp_path: Path) -> ProjectFilesystem:
    root = tmp_path / "project"
    root.mkdir()
    return ProjectFilesystem(root, directory_identity=compute_directory_identity(root))


def test_write_regular_file_creates_and_skips_same(tmp_path: Path) -> None:
    fs = _fs(tmp_path)
    data = b"hello export\n"
    assert fs.write_regular_file("src/a.txt", data) == "written"
    assert (tmp_path / "project" / "src" / "a.txt").read_bytes() == data
    assert fs.write_regular_file("src/a.txt", data) == "skipped_same"


def test_write_regular_file_conflict_without_overwrite(tmp_path: Path) -> None:
    fs = _fs(tmp_path)
    path = tmp_path / "project" / "readme.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"old")
    assert fs.write_regular_file("readme.md", b"new") == "conflict"
    assert path.read_bytes() == b"old"
    assert fs.write_regular_file("readme.md", b"new", overwrite=True) == "written"
    assert path.read_bytes() == b"new"


def test_write_regular_file_rejects_traversal(tmp_path: Path) -> None:
    fs = _fs(tmp_path)
    with pytest.raises(ProjectFilesystemError) as exc:
        fs.write_regular_file("../escape.txt", b"x")
    assert exc.value.code in {"invalid_relative_path", "traversal_denied"}


def test_write_regular_file_hash_integrity(tmp_path: Path) -> None:
    fs = _fs(tmp_path)
    payload = b"abc" * 100
    fs.write_regular_file("bin/data.bin", payload)
    digest = hashlib.sha256((tmp_path / "project" / "bin" / "data.bin").read_bytes()).hexdigest()
    assert digest == hashlib.sha256(payload).hexdigest()
