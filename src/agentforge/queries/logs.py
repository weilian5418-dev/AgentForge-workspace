"""Bounded log slice reads by opaque log id (D12.10 / D18-03)."""

from __future__ import annotations

import os
from pathlib import Path

from agentforge.queries.authorization import AuthenticatedPrincipal

try:
    import stat as stat_mod
except ImportError:  # pragma: no cover
    stat_mod = None  # type: ignore[assignment]


class LogQueryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


MAX_SLICE_BYTES = 64 * 1024


def _reject_reparse(path: Path) -> None:
    if path.is_symlink():
        raise LogQueryError("forbidden", "symlink log rejected")
    if os.name == "nt" and hasattr(os, "stat"):
        try:
            st = os.stat(path, follow_symlinks=False)
        except OSError as exc:
            raise LogQueryError("not_found", str(path.name)) from exc
        # Windows reparse point
        if stat_mod is not None and getattr(st, "st_file_attributes", 0) & 0x400:
            raise LogQueryError("forbidden", "reparse log rejected")


def read_log_slice(
    *,
    log_root: Path,
    log_id: str,
    offset: int,
    limit: int,
    principal: AuthenticatedPrincipal,
    owner_run_id: str | None = None,
) -> dict[str, object]:
    """Seek+read at most limit+1 bytes. Never load the whole file into memory."""
    if not principal.credential_id:
        raise LogQueryError("unauthorized", "principal required")
    if "deny_logs" in principal.scopes:
        raise LogQueryError("forbidden", "log read denied")
    if not log_id or "/" in log_id or "\\" in log_id or ".." in log_id:
        raise LogQueryError("invalid_request", "illegal log id")
    if offset < 0 or limit < 1:
        raise LogQueryError("invalid_request", "offset/limit invalid")
    limit = min(limit, MAX_SLICE_BYTES)

    root = Path(log_root).resolve()
    path = (root / f"{log_id}.log").resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise LogQueryError("forbidden", "log path escape") from exc
    if not path.is_file():
        raise LogQueryError("not_found", log_id)
    _reject_reparse(path)

    # Optional owner binding — when provided, require matching opaque prefix convention.
    if owner_run_id and not (log_id == owner_run_id or log_id.startswith(f"{owner_run_id}.")):
        raise LogQueryError("forbidden", "logId not bound to authorized run")

    # Re-check identity after open to reduce TOCTOU (replace-after-check).
    with path.open("rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat_mod.S_ISREG(st.st_mode):
            raise LogQueryError("forbidden", "log is not a regular file")
        size = st.st_size
        if offset > size:
            raise LogQueryError("invalid_request", "offset beyond end")
        fh.seek(offset)
        # Read limit+1 to detect truncation without loading the whole file.
        buf = fh.read(limit + 1)
    truncated = len(buf) > limit
    slice_bytes = buf[:limit]
    return {
        "logId": log_id,
        "offset": offset,
        "limit": limit,
        "bytes": len(slice_bytes),
        "truncated": truncated,
        "fileSize": size,
        "content": slice_bytes.decode("utf-8", errors="replace"),
        "contentType": "text/plain; charset=utf-8",
    }


# Back-compat name used by D18 evidence path.
read_authorized_log_slice = read_log_slice
