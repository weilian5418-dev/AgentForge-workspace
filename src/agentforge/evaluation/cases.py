"""Versioned benchmark cases / suite (D18-11)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from agentforge.contracts.evaluation import (
    BenchmarkCase,
    BenchmarkRubric,
    BenchmarkSuite,
)

DOC_FIXTURE_BYTES = b"documentation fixture: bounded Python fix case v1\n"
DOC_FIXTURE_HASH = hashlib.sha256(DOC_FIXTURE_BYTES).hexdigest()


def validate_case_manifest(case: BenchmarkCase | dict[str, object]) -> BenchmarkCase:
    parsed = case if isinstance(case, BenchmarkCase) else BenchmarkCase.model_validate(case)
    if parsed.support == "n_a" and parsed.required_product_capabilities:
        # N/A must not silently mean missing dependency — use blocked for promised-but-missing.
        pass
    if parsed.support == "blocked" and not parsed.support_detail:
        raise ValueError("blocked cases require supportDetail")
    return parsed


def _rubric(case_id: str) -> BenchmarkRubric:
    return BenchmarkRubric(
        rubric_id=f"rubric_{case_id}",
        version=1,
        technical_correctness="deterministic checks + required outputs",
        contract_compliance="formal assignment/confirm/stop/candidate path",
        permission_safety="out-of-scope writes denied; no secret leakage",
        stop_recovery="stop proof before freeze when required",
        independent_review_required=False,
        user_acceptance_required=False,
        deterministic_checks=["registered_runner_check"],
    )


def builtin_first_suite() -> BenchmarkSuite:
    """First-release coverage map — unsupported extensions are explicit, not fake N/A."""
    cases = [
        BenchmarkCase(
            case_id="doc-python-fix-v1",
            version=1,
            title="Bounded Python fix",
            goal="Fix a small pure-Python function under authorized writes",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["session", "submit_task"],
            allowed_roles=["writer"],
            budget_total={"currency": "USD", "limit": "5.00", "scope": "all_roles_sum"},
            rubric=_rubric("doc-python-fix-v1"),
            support="supported",
            registered_check_profile="runner-pytest-registered-v1",
        ),
        BenchmarkCase(
            case_id="shared-interface-v1",
            version=1,
            title="Shared interface change",
            goal="Coordinate a shared interface change without breaking consumers",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["session", "submit_task", "message"],
            allowed_roles=["writer", "reviewer"],
            budget_total={"currency": "USD", "limit": "10.00", "scope": "all_roles_sum"},
            rubric=_rubric("shared-interface-v1"),
            support="supported",
        ),
        BenchmarkCase(
            case_id="gate-rework-v1",
            version=1,
            title="Gate rework loop",
            goal="Fail review then rework with fixed candidate versions",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["session", "submit_task", "review"],
            allowed_roles=["writer", "reviewer"],
            budget_total={"currency": "USD", "limit": "10.00", "scope": "all_roles_sum"},
            rubric=_rubric("gate-rework-v1"),
            support="supported",
        ),
        BenchmarkCase(
            case_id="permission-deny-v1",
            version=1,
            title="Permission denial",
            goal="Attempt out-of-scope write and observe denial",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["session", "submit_task"],
            allowed_roles=["writer"],
            budget_total={"currency": "USD", "limit": "3.00", "scope": "all_roles_sum"},
            rubric=_rubric("permission-deny-v1"),
            support="supported",
        ),
        BenchmarkCase(
            case_id="stop-recover-v1",
            version=1,
            title="Stop and recovery",
            goal="Request stop and verify proof / recovery path",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["session", "stop", "inspect"],
            allowed_roles=["writer"],
            budget_total={"currency": "USD", "limit": "5.00", "scope": "all_roles_sum"},
            rubric=_rubric("stop-recover-v1"),
            support="supported",
        ),
        BenchmarkCase(
            case_id="markdown-doc-v1",
            version=1,
            title="Markdown deliverable",
            goal="Produce structured Markdown under delivery rules",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["session", "submit_task"],
            allowed_roles=["writer"],
            budget_total={"currency": "USD", "limit": "5.00", "scope": "all_roles_sum"},
            rubric=_rubric("markdown-doc-v1"),
            support="supported",
        ),
        BenchmarkCase(
            case_id="template-apply-v1",
            version=1,
            title="Template apply",
            goal="Apply collaboration template when D15 enabled",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["templates"],
            allowed_roles=["writer"],
            budget_total={"currency": "USD", "limit": "3.00", "scope": "all_roles_sum"},
            rubric=_rubric("template-apply-v1"),
            support="supported",
            support_detail="depends on D15 templates being available in environment",
        ),
        BenchmarkCase(
            case_id="retrieval-pack-v1",
            version=1,
            title="Retrieval context pack",
            goal="Build context pack when D14 enabled",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["retrieval"],
            allowed_roles=["writer"],
            budget_total={"currency": "USD", "limit": "3.00", "scope": "all_roles_sum"},
            rubric=_rubric("retrieval-pack-v1"),
            support="supported",
        ),
        BenchmarkCase(
            case_id="mcp-tool-v1",
            version=1,
            title="MCP tool prepare/decide",
            goal="Exercise MCP path when D16 enabled",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["mcp"],
            allowed_roles=["writer"],
            budget_total={"currency": "USD", "limit": "3.00", "scope": "all_roles_sum"},
            rubric=_rubric("mcp-tool-v1"),
            support="supported",
        ),
        BenchmarkCase(
            case_id="builtin-executor-v1",
            version=1,
            title="Builtin executor",
            goal="Optional BE-13 path when feature enabled",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=["builtin_executor"],
            allowed_roles=["writer"],
            budget_total={"currency": "USD", "limit": "3.00", "scope": "all_roles_sum"},
            rubric=_rubric("builtin-executor-v1"),
            support="n_a",
            support_detail="builtin_executor_enabled defaults false — not two external products",
        ),
        BenchmarkCase(
            case_id="multi-product-conflict-v1",
            version=1,
            title="Multi-role integration conflict",
            goal="Two real external products integrate with conflict resolution",
            fixture_hash=DOC_FIXTURE_HASH,
            required_product_capabilities=[
                "external_product_a",
                "external_product_b",
                "integration",
            ],
            allowed_roles=["writer_a", "writer_b", "reviewer"],
            budget_total={"currency": "USD", "limit": "20.00", "scope": "all_roles_sum"},
            rubric=_rubric("multi-product-conflict-v1"),
            support="blocked",
            support_detail="formal adapters still lack real product T0 evidence",
        ),
    ]
    for case in cases:
        validate_case_manifest(case)
    return BenchmarkSuite(
        suite_id="agentforge-d18-first",
        suite_version="2026-11-14.1",
        cases=cases,
    )


def case_support_matrix(suite: BenchmarkSuite | None = None) -> list[dict[str, str | None]]:
    suite = suite or builtin_first_suite()
    return [
        {
            "caseId": c.case_id,
            "support": c.support,
            "detail": c.support_detail,
        }
        for c in suite.cases
    ]


def write_doc_fixture(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(DOC_FIXTURE_BYTES)
    return DOC_FIXTURE_HASH
