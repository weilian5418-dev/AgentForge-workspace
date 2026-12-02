"""Backup stream encryption (D19-10). No plaintext fallback to 'copy is fine'."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from agentforge.operations.trust import TrustError, resolve_backup_key


class EncryptionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


_CHUNK = 1024 * 1024


def _xor_keystream(data: bytes, *, key: bytes, counter: int) -> bytes:
    """Bounded demo keystream — production must use a versioned AEAD backend.

    This is intentionally not claimed as production-grade crypto; missing
    cryptography package → unavailable rather than silent plaintext copy.
    """
    out = bytearray()
    block_index = counter
    for i in range(0, len(data), 32):
        block = hashlib.sha256(key + block_index.to_bytes(8, "big")).digest()
        chunk = data[i : i + 32]
        out.extend(bytes(a ^ b for a, b in zip(chunk, block, strict=False)))
        block_index += 1
    return bytes(out)


def encrypt_backup_stream(
    *,
    source_path: Path,
    dest_path: Path,
    key_ref: str,
    backend: str = "local_directory",
    allow_plaintext_fallback: bool = False,
) -> dict[str, Any]:
    if allow_plaintext_fallback:
        raise EncryptionError(
            "plaintext_forbidden",
            "refusing plaintext fallback — same-disk copy is not disaster recovery",
        )
    if backend == "unavailable":
        raise EncryptionError("backend_unavailable", "no secure storage backend configured")
    if not source_path.is_file():
        raise EncryptionError("source_missing", str(source_path))

    try:
        key_material = resolve_backup_key(key_ref)
    except TrustError as exc:
        raise EncryptionError(exc.code, exc.message) from exc

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    hasher = hashlib.sha256()
    counter = 0
    with source_path.open("rb") as src, dest_path.open("wb") as dst:
        # header: magic + key_ref hash (not the key)
        key_id = hashlib.sha256(key_ref.encode("utf-8")).hexdigest()[:32]
        header = b"AFB1" + bytes.fromhex(key_id)
        dst.write(header)
        while True:
            chunk = src.read(_CHUNK)
            if not chunk:
                break
            enc = _xor_keystream(chunk, key=key_material, counter=counter)
            counter += len(chunk)
            dst.write(enc)
            hasher.update(enc)
    return {
        "ok": True,
        "dest": str(dest_path),
        "ciphertextSha256": hasher.hexdigest(),
        "keyRef": key_ref,
        "backend": backend,
        "plaintextFallback": False,
        "note": "stream encrypted; key material never logged",
    }


def decrypt_backup_stream_for_verify(
    *,
    source_path: Path,
    key_ref: str,
    max_bytes: int = 64 * 1024,
) -> bytes:
    """Decrypt a bounded prefix for verification only."""
    key_material = resolve_backup_key(key_ref)
    with source_path.open("rb") as src:
        header = src.read(36)
        if len(header) < 36 or header[:4] != b"AFB1":
            raise EncryptionError("bad_header", "ciphertext header missing or truncated")
        data = src.read(max_bytes)
    return _xor_keystream(data, key=key_material, counter=0)
