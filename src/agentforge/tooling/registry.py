"""MCP server config registration — draft only, no network."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from agentforge.contracts.tools import (
    McpServerConfigCreateRequest,
    McpServerSummary,
    validate_support_matrix,
)
from agentforge.tooling.contracts import RegisteredEndpoint
from agentforge.tooling.network import network_policy_hash, validate_registered_endpoint
from agentforge.tooling.repository import ToolingRepository, ToolingRepositoryError


class RegistryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def register_server_config(
    session: Session,
    *,
    request: McpServerConfigCreateRequest,
    owner_principal: str,
    created_by: str,
) -> McpServerSummary:
    try:
        validate_support_matrix(
            transport=request.transport,
            protocols=list(request.expected_protocols),
        )
    except ValueError as exc:
        raise RegistryError("support_matrix_rejected", str(exc)) from exc

    endpoint_json = None
    stdio_json = None
    network_policy_ref = None
    allow_loopback = False
    if request.transport == "streamable_http":
        assert request.endpoint is not None
        endpoint_json = request.endpoint.model_dump(by_alias=True, mode="json")
        network_policy_ref = request.endpoint.network_policy_ref
        allow_loopback = request.endpoint.allow_loopback
        network_class = "local" if allow_loopback else "remote"
        try:
            validate_registered_endpoint(
                RegisteredEndpoint(
                    url=request.endpoint.url,
                    transport="streamable_http",
                    network_policy_ref=network_policy_ref,
                    allow_loopback=allow_loopback,
                ),
                network_class=network_class,
                resolve_dns=False,
            )
        except Exception as exc:
            raise RegistryError("endpoint_rejected", str(exc)) from exc
    else:
        assert request.stdio is not None
        from agentforge.tooling.execution_profiles import (
            ExecutionProfileError,
            validate_execution_profile,
        )
        from agentforge.tooling.transports.stdio import stdio_support_matrix

        matrix = stdio_support_matrix()
        if matrix["status"] == "unsupported":
            raise RegistryError(
                "EXECUTION_PROFILE_UNAVAILABLE",
                matrix["detail"],
            )
        try:
            validate_execution_profile(
                profile_ref=request.stdio.execution_profile_ref,
                profile_version=request.stdio.profile_version,
            )
        except ExecutionProfileError as exc:
            raise RegistryError(exc.code, exc.message) from exc
        stdio_json = request.stdio.model_dump(by_alias=True, mode="json")
        network_policy_ref = None

    np_hash = network_policy_hash(
        network_class="local" if allow_loopback else "remote",
        allow_redirects=False,
        allow_loopback=allow_loopback,
        proxy_url=None,
    )
    repo = ToolingRepository(session)
    now = datetime.now(UTC)
    try:
        server, config = repo.insert_server_config(
            display_name=request.display_name,
            owner_principal=owner_principal,
            created_by=created_by,
            transport=request.transport,
            endpoint_json=endpoint_json,
            stdio_json=stdio_json,
            network_policy_ref=network_policy_ref,
            network_policy_hash=np_hash,
            credential_ref=request.credential_ref,
            credential_version=1 if request.credential_ref else None,
            expected_protocols=list(request.expected_protocols),
            timeouts_json=request.timeouts.model_dump(by_alias=True, mode="json"),
            now=now,
            enabled=request.enabled,
        )
    except ToolingRepositoryError as exc:
        raise RegistryError(exc.code, exc.message) from exc
    repo.record_audit(
        action="register",
        actor=created_by,
        now=now,
        server_id=server.id,
        summary={"configVersion": config.config_version, "transport": config.transport},
    )
    return McpServerSummary(
        server_id=server.id,
        display_name=server.display_name,
        transport=config.transport,  # type: ignore[arg-type]
        status=server.status,  # type: ignore[arg-type]
        config_version=server.config_version,
        config_hash=config.config_hash,
        catalog_status=server.catalog_status,  # type: ignore[arg-type]
        supported_protocols=list(config.expected_protocols_json or []),
    )
