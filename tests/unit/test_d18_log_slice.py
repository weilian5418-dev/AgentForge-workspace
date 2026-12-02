"""D18-03: bounded seek log reads — memory does not grow with file size."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.queries.logs import LogQueryError, read_log_slice


def _principal(*scopes: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        credential_id="api_bearer",
        credential_version=1,
        actor_ref="user:test",
        scopes=frozenset(scopes),
    )


def test_seek_read_does_not_load_entire_file(tmp_path: Path) -> None:
    root = tmp_path / "checks"
    root.mkdir()
    # 256 KiB file — slice must not return the whole content
    big = b"A" * (256 * 1024)
    (root / "run1.log").write_bytes(big)
    result = read_log_slice(
        log_root=root,
        log_id="run1",
        offset=0,
        limit=4096,
        principal=_principal(),
    )
    assert result["bytes"] == 4096
    assert result["truncated"] is True
    assert result["fileSize"] == len(big)
    assert len(result["content"]) == 4096  # type: ignore[arg-type]


def test_offset_middle_and_owner_binding(tmp_path: Path) -> None:
    root = tmp_path / "checks"
    root.mkdir()
    (root / "run_abc.detail.log").write_bytes(b"0123456789")
    result = read_log_slice(
        log_root=root,
        log_id="run_abc.detail",
        offset=5,
        limit=3,
        principal=_principal(),
        owner_run_id="run_abc",
    )
    assert result["content"] == "567"
    assert result["truncated"] is True


def test_rejects_path_escape_and_deny_scope(tmp_path: Path) -> None:
    root = tmp_path / "checks"
    root.mkdir()
    (root / "ok.log").write_text("hi", encoding="utf-8")
    with pytest.raises(LogQueryError) as exc:
        read_log_slice(
            log_root=root,
            log_id="../escape",
            offset=0,
            limit=10,
            principal=_principal(),
        )
    assert exc.value.code == "invalid_request"
    with pytest.raises(LogQueryError) as exc2:
        read_log_slice(
            log_root=root,
            log_id="ok",
            offset=0,
            limit=10,
            principal=_principal("deny_logs"),
        )
    assert exc2.value.code == "forbidden"


def test_owner_mismatch_forbidden(tmp_path: Path) -> None:
    root = tmp_path / "checks"
    root.mkdir()
    (root / "other.log").write_text("x", encoding="utf-8")
    with pytest.raises(LogQueryError) as exc:
        read_log_slice(
            log_root=root,
            log_id="other",
            offset=0,
            limit=10,
            principal=_principal(),
            owner_run_id="run_abc",
        )
    assert exc.value.code == "forbidden"
