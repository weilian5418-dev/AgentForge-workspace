"""Trusted logical policyKey → server-side policy binding (not authorization)."""

from __future__ import annotations

from dataclasses import dataclass

from agentforge.templates.contracts import TemplateYamlError

KNOWN_POLICY_KEYS = frozenset({"restricted", "standard_read", "review_readonly"})


@dataclass(frozen=True, slots=True)
class ResolvedPolicyBinding:
    logical_key: str
    tool_policy_id: str
    policy_version: str


def resolve_policy_requirements(policy_key: str) -> ResolvedPolicyBinding:
    if policy_key not in KNOWN_POLICY_KEYS:
        raise TemplateYamlError(
            "unknown_policy_key",
            f"Unknown template policyKey: {policy_key}",
            field_path="policyKey",
        )
    # Binding IDs are server-assigned labels; grants still authorize real actions.
    return ResolvedPolicyBinding(
        logical_key=policy_key,
        tool_policy_id=f"policy:{policy_key}",
        policy_version="template-policy-v1",
    )
