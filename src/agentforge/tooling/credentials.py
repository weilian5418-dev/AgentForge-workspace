"""MCP-isolated credential references — secrets never enter digests or logs."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from agentforge.tooling.auth import McpAuthError
from agentforge.tooling.contracts import AuthProfile, CredentialRef


class McpCredentialStore(Protocol):
    def put(
        self,
        *,
        secret: str,
        auth_profile: AuthProfile,
        audience: str | None,
    ) -> CredentialRef: ...

    def resolve(self, credential_ref: str, *, version: int) -> str: ...

    def describe(self, credential_ref: str, *, version: int) -> CredentialRef: ...

    def revoke(self, credential_ref: str, *, version: int) -> None: ...


@dataclass
class _StoredSecret:
    secret: str
    ref: CredentialRef


@dataclass
class InMemoryMcpCredentialStore:
    """Process-local synthetic store for tests. Marked non-production."""

    production_safe: bool = False
    _items: dict[tuple[str, int], _StoredSecret] = field(default_factory=dict)

    def put(
        self,
        *,
        secret: str,
        auth_profile: AuthProfile,
        audience: str | None,
    ) -> CredentialRef:
        if auth_profile == "oauth_unsupported":
            raise McpAuthError("oauth_unsupported", "OAuth credentials are not supported")
        if not secret or not secret.strip():
            raise McpAuthError("empty_secret", "Credential secret is required")
        if "\n" in secret or "\r" in secret:
            raise McpAuthError("invalid_secret", "Credential secret must be a single line")
        ref_id = f"mcpcred_{secrets.token_hex(16)}"
        meta = CredentialRef(
            credential_ref=ref_id,
            version=1,
            auth_profile=auth_profile,
            audience=audience,
            status="active",
        )
        self._items[(ref_id, 1)] = _StoredSecret(secret=secret, ref=meta)
        return meta

    def resolve(self, credential_ref: str, *, version: int) -> str:
        item = self._items.get((credential_ref, version))
        if item is None:
            raise McpAuthError("credential_not_found", "MCP credential not found")
        if item.ref.status != "active":
            raise McpAuthError("credential_inactive", "MCP credential is not active")
        return item.secret

    def describe(self, credential_ref: str, *, version: int) -> CredentialRef:
        item = self._items.get((credential_ref, version))
        if item is None:
            raise McpAuthError("credential_not_found", "MCP credential not found")
        return item.ref

    def revoke(self, credential_ref: str, *, version: int) -> None:
        item = self._items.get((credential_ref, version))
        if item is None:
            raise McpAuthError("credential_not_found", "MCP credential not found")
        item.ref = item.ref.model_copy(update={"status": "revoked"})


def resolve_mcp_credential(
    store: McpCredentialStore,
    *,
    credential_ref: str,
    version: int,
) -> tuple[CredentialRef, str]:
    """Resolve secret for connector use only. Callers must not log the secret."""
    meta = store.describe(credential_ref, version=version)
    if meta.status != "active":
        raise McpAuthError("credential_inactive", "MCP credential is not active")
    secret = store.resolve(credential_ref, version=version)
    return meta, secret


def redact_for_log(value: str) -> str:
    if not value:
        return ""
    return "***"


def credential_audit_stamp(*, credential_ref: str, version: int) -> dict[str, str | int]:
    return {
        "credentialRef": credential_ref,
        "version": version,
        "resolvedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "secret": redact_for_log("present"),
    }
