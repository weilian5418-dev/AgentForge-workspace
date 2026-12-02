"""Portable-field whitelist — reject runtime/permission identity on import."""

from __future__ import annotations

from typing import Any

from agentforge.contracts.templates import TemplateDocumentV3
from agentforge.templates.contracts import TemplateParseIssue, TemplateYamlError

FORBIDDEN_KEYS = frozenset(
    {
        "sessionRef",
        "sessionId",
        "instanceId",
        "attemptId",
        "agentProfileId",
        "installationId",
        "providerProfileId",
        "credentialRef",
        "secretRef",
        "grantId",
        "directoryGrantId",
        "approvalId",
        "permissionOperationId",
        "candidateId",
        "releaseId",
        "acceptanceId",
        "workspaceRoot",
        "cwd",
        "absolutePath",
        "shell",
        "argv",
        "hooks",
        "mcpServers",
        "mcpServer",
        "command",
        "pipInstall",
        "sourceRunId",
        "planHash",
        "confirmationRequestId",
        "nativeSessionId",
        "modelCallId",
        "budgetAccountId",
        "reservationId",
    }
)


def _walk_forbidden(value: Any, *, path: str, issues: list[TemplateParseIssue]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            field = f"{path}.{key}" if path != "$" else key
            if key in FORBIDDEN_KEYS:
                issues.append(
                    TemplateParseIssue(
                        code="portable_forbidden_field",
                        field_path=field,
                        message=f"Forbidden runtime/permission field: {key}",
                    )
                )
            _walk_forbidden(item, path=field, issues=issues)
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _walk_forbidden(item, path=f"{path}[{index}]", issues=issues)


def validate_portable_document(document: TemplateDocumentV3) -> list[TemplateParseIssue]:
    """Structural portability checks beyond pydantic extra=forbid."""
    issues: list[TemplateParseIssue] = []
    payload = document.model_dump(mode="json", by_alias=True, exclude_none=True)
    _walk_forbidden(payload, path="$", issues=issues)
    if document.provenance is not None and document.provenance.claimed_outcome == "accepted":
        # claimed accepted is allowed as an unverified declaration, but never as authority.
        pass
    for role in document.plan.roles:
        for capability in role.required_capabilities:
            lowered = capability.lower()
            if any(token in lowered for token in ("mcp", "hook", "shell_exec", "pip_install")):
                issues.append(
                    TemplateParseIssue(
                        code="portable_unsupported_capability",
                        field_path=f"plan.roles.{role.id}.requiredCapabilities",
                        message=f"Unsupported portable capability requirement: {capability}",
                    )
                )
    if document.plan.integration_policy is not None:
        for check in document.plan.integration_policy.checks:
            for key in check.config:
                if key in {"shell", "cmd", "command", "pipInstall", "network", "argv"}:
                    issues.append(
                        TemplateParseIssue(
                            code="portable_forbidden_config",
                            field_path=f"integrationPolicy.checks.{check.check_id}.config.{key}",
                            message=f"Forbidden check config key: {key}",
                        )
                    )
    return issues


def require_portable_document(document: TemplateDocumentV3) -> None:
    issues = validate_portable_document(document)
    if issues:
        first = issues[0]
        raise TemplateYamlError(first.code, first.message, field_path=first.field_path)
