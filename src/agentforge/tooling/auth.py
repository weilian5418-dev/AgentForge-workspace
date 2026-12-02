"""MCP auth capability matrix — OAuth remains explicitly unsupported in Group A."""

from __future__ import annotations

from typing import Literal

from agentforge.tooling.contracts import AuthProfile, CredentialRef

AuthDecision = Literal["allow", "unsupported", "forbidden"]


class McpAuthError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def resolve_auth_profile(
    *,
    wants_oauth: bool,
    has_static_credential: bool,
    local_unauthenticated: bool,
) -> AuthProfile:
    if wants_oauth:
        return "oauth_unsupported"
    if has_static_credential:
        return "static_bearer"
    if local_unauthenticated:
        return "none_local"
    raise McpAuthError("auth_required", "MCP endpoint requires an auth profile")


def apply_auth_for_resource(
    credential: CredentialRef | None,
    *,
    resource_audience: str | None,
    auth_profile: AuthProfile,
) -> AuthDecision:
    """Decide whether auth may be applied for a registered resource.

    Does not return secret material. OAuth is always unsupported until implemented.
    """
    if auth_profile == "oauth_unsupported":
        return "unsupported"
    if auth_profile == "none_local":
        if credential is not None:
            return "forbidden"
        return "allow"
    if auth_profile == "static_bearer":
        if credential is None:
            return "forbidden"
        if credential.status != "active":
            return "forbidden"
        if credential.auth_profile != "static_bearer":
            return "forbidden"
        if resource_audience and credential.audience and credential.audience != resource_audience:
            raise McpAuthError(
                "audience_mismatch",
                "Credential audience does not match resource",
            )
        return "allow"
    return "forbidden"
