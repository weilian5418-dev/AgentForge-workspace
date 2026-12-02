"""D20 Group B: dual-product T0 verifiers (fail-closed)."""

from __future__ import annotations

from agentforge.quality.formal_client import FormalClient
from agentforge.quality.native_verifiers import (
    inject_authorized_interruption,
    run_native_approval_roundtrip,
    verify_native_scope_and_ack,
    verify_quiescent_candidate,
    verify_recovery_without_replay,
)
from agentforge.quality.product_matrix import assert_dual_external_products
from agentforge.quality.scenarios.t0 import (
    run_dual_product_task,
    verify_developer_workspaces,
    verify_t0_chain,
)
from agentforge.quality.verifiers import (
    run_independent_review,
    verify_bound_acceptance,
    verify_check_execution,
    verify_integration_provenance,
    verify_message_receipts,
    verify_rework_chain,
)


def _two_products() -> list[dict]:
    return [
        {
            "productId": "prod_a",
            "adapterId": "ad_a",
            "kind": "external",
            "authStatus": "authenticated",
            "capabilities": {"nativeApproval": "supported", "createSession": "supported"},
        },
        {
            "productId": "prod_b",
            "adapterId": "ad_b",
            "kind": "external",
            "authStatus": "authenticated",
            "capabilities": {"nativeApproval": "supported", "createSession": "supported"},
        },
    ]


def test_builtin_does_not_satisfy_fr06() -> None:
    products = [
        {"productId": "builtin_1", "kind": "builtin", "adapterId": "b1"},
        {"productId": "builtin_2", "kind": "builtin", "adapterId": "b2"},
    ]
    result = assert_dual_external_products(products)
    assert result["ok"] is False
    assert any("builtin" in b or "need_two" in b for b in result["blockers"])


def test_dual_product_execute_false_not_run() -> None:
    result = run_dual_product_task(products=_two_products(), execute=False)
    assert result["status"] == "not_run"
    assert result["runId"] is None


def test_dual_product_execute_without_hook_blocked() -> None:
    result = run_dual_product_task(
        products=_two_products(),
        execute=True,
        authorize=True,
        client=FormalClient(create_run=None),
        workspaces=[
            {
                "workspaceId": "ws_a",
                "sessionRef": "s_a",
                "confirmed": True,
                "cwdVerified": True,
            },
            {
                "workspaceId": "ws_b",
                "sessionRef": "s_b",
                "confirmed": True,
                "cwdVerified": True,
            },
        ],
    )
    assert result["status"] == "blocked"
    assert "create_run_hook_absent" in result["blockers"]


def test_unconfirmed_writes_blocked() -> None:
    result = verify_developer_workspaces(
        [
            {
                "workspaceId": "ws_a",
                "sessionRef": "s_a",
                "confirmed": False,
                "writesObserved": True,
                "cwdVerified": True,
            },
            {
                "workspaceId": "ws_b",
                "sessionRef": "s_b",
                "confirmed": True,
                "cwdVerified": True,
            },
        ]
    )
    assert result["ok"] is False
    assert any("unconfirmed_writes" in b for b in result["blockers"])


def test_self_review_rejected() -> None:
    result = run_independent_review(
        {
            "reviewerInstanceId": "inst_1",
            "producerInstanceId": "inst_1",
            "findings": [{"code": "defect"}],
            "legalResponder": True,
            "bindingFingerprintMatch": True,
        }
    )
    assert result["ok"] is False
    assert "self_review_forbidden" in result["blockers"]


def test_human_forward_not_automatic_receipt() -> None:
    result = verify_message_receipts(
        [
            {
                "messageId": "m1",
                "status": "delivered",
                "humanForwarded": True,
                "countsAsAutomatic": True,
            }
        ]
    )
    assert result["ok"] is False


def test_rework_requires_new_candidate() -> None:
    result = verify_rework_chain(
        {
            "reworkOrderId": "rw_1",
            "targetRoleId": "role_dev",
            "originalDeveloperRoleId": "role_dev",
            "oldCandidateId": "cand_1",
            "newCandidateId": "cand_1",
            "affectedReviewsInvalidated": True,
            "affectedChecksReran": True,
            "roundsRemaining": 1,
            "problemDigestMatch": True,
        }
    )
    assert result["ok"] is False
    assert "same_candidate_after_rework" in result["blockers"]


def test_native_requires_approve_and_reject() -> None:
    result = run_native_approval_roundtrip(
        approve_record=None,
        reject_record=None,
        execute=True,
    )
    assert result["ok"] is False
    assert "missing_approve_chain" in result["blockers"]
    assert "missing_reject_chain" in result["blockers"]


def test_native_reject_must_not_execute() -> None:
    result = verify_native_scope_and_ack(
        {
            "capability": "supported",
            "nativeRequestId": "nr_1",
            "userDecision": "reject",
            "ackSource": "adapter_host",
            "executionEffect": "executed",
            "nativeConfirmed": False,
        }
    )
    assert result["ok"] is False
    assert "reject_but_executed" in result["blockers"]


def test_mcp_permit_not_native() -> None:
    result = verify_native_scope_and_ack(
        {
            "capability": "supported",
            "nativeRequestId": "nr_2",
            "userDecision": "approve",
            "ackSource": "adapter_host",
            "executionEffect": "executed",
            "platformMcpPermitAsNative": True,
        }
    )
    assert result["ok"] is False
    assert "mcp_permit_as_native" in result["blockers"]


def test_interruption_requires_auth() -> None:
    result = inject_authorized_interruption(authorize=False)
    assert result["status"] == "blocked"


def test_stop_unknown_cannot_freeze() -> None:
    result = verify_quiescent_candidate(
        {"stopStatus": "unknown", "freezeRequested": True, "contentHash": "a" * 64}
    )
    assert result["ok"] is False
    assert "stop_unknown_cannot_freeze" in result["blockers"]


def test_recovery_rejects_old_worker_writeback() -> None:
    result = verify_recovery_without_replay(
        {
            "oldWorkerWroteBack": True,
            "sessionOk": True,
            "workspaceOk": True,
            "newFenceId": "f2",
            "oldFenceId": "f1",
        }
    )
    assert result["ok"] is False
    assert "old_worker_wrote_back" in result["blockers"]


def test_files_ok_not_session_recovery() -> None:
    result = verify_recovery_without_replay(
        {
            "filesOk": True,
            "sessionOk": False,
            "workspaceOk": True,
            "newFenceId": "f2",
            "oldFenceId": "f1",
        }
    )
    assert result["ok"] is False
    assert "files_ok_not_session_recovery" in result["blockers"]


def test_empty_checks_fail() -> None:
    result = verify_check_execution({"testsCollected": 0, "allSkipped": False})
    assert result["ok"] is False
    assert "no_tests_collected" in result["blockers"]


def test_accept_cannot_rewrite_technical_failed() -> None:
    result = verify_bound_acceptance(
        {
            "userDecision": "accept",
            "technicalOutcome": "failed",
            "rewroteTechnicalOutcome": True,
            "manifestHash": "a" * 64,
            "boundManifestHash": "a" * 64,
            "integrationVersionId": "iv_1",
            "boundIntegrationVersionId": "iv_1",
            "revision": 1,
            "boundRevision": 1,
        }
    )
    assert result["ok"] is False
    assert "accept_rewrote_technical_failed" in result["blockers"]


def test_integration_requires_released_sources() -> None:
    result = verify_integration_provenance(
        {
            "integrationVersionId": "iv_1",
            "sourcesReleased": False,
            "independentWorkspace": True,
            "contentHash": "b" * 64,
        }
    )
    assert result["ok"] is False


def test_t0_chain_empty_needs_verification() -> None:
    result = verify_t0_chain({"products": [], "execute": False})
    assert result["ok"] is False
    assert result["decision"] == "needs_verification"
    assert result["releaseEligible"] is False


def test_t0_chain_full_happy_path() -> None:
    evidence = {
        "execute": True,
        "products": _two_products(),
        "workspaces": [
            {
                "workspaceId": "ws_a",
                "sessionRef": "s_a",
                "confirmed": True,
                "cwdVerified": True,
            },
            {
                "workspaceId": "ws_b",
                "sessionRef": "s_b",
                "confirmed": True,
                "cwdVerified": True,
            },
        ],
        "receipts": [
            {"messageId": "m1", "status": "delivered"},
            {"messageId": "m2", "status": "acked"},
        ],
        "review": {
            "reviewerInstanceId": "rev_1",
            "producerInstanceId": "dev_1",
            "findings": [{"code": "bug"}],
            "legalResponder": True,
            "bindingFingerprintMatch": True,
            "verdict": "unsupported",
        },
        "rework": {
            "reworkOrderId": "rw_1",
            "targetRoleId": "role_dev",
            "originalDeveloperRoleId": "role_dev",
            "oldCandidateId": "cand_old",
            "newCandidateId": "cand_new",
            "affectedReviewsInvalidated": True,
            "affectedChecksReran": True,
            "roundsRemaining": 2,
            "problemDigestMatch": True,
        },
        "native": {
            "approve": {
                "capability": "supported",
                "nativeRequestId": "nr_a",
                "userDecision": "approve",
                "ackSource": "adapter_host",
                "executionEffect": "executed",
            },
            "reject": {
                "capability": "supported",
                "nativeRequestId": "nr_r",
                "userDecision": "reject",
                "ackSource": "adapter_host",
                "executionEffect": "denied",
                "nativeConfirmed": False,
            },
        },
        "stop": {
            "stopStatus": "stopped",
            "childProcessRunning": False,
            "writesContinuing": False,
            "contentHash": "c" * 64,
        },
        "recovery": {
            "sessionOk": True,
            "workspaceOk": True,
            "filesOk": True,
            "newFenceId": "f2",
            "oldFenceId": "f1",
        },
        "integration": {
            "integrationVersionId": "iv_1",
            "sourcesReleased": True,
            "independentWorkspace": True,
            "contentHash": "d" * 64,
            "manifestHash": "e" * 64,
            "boundManifestHash": "e" * 64,
        },
        "checks": {"testsCollected": 3, "allSkipped": False, "exitCode": 0},
        "acceptance": {
            "userDecision": "accept",
            "technicalOutcome": "passed",
            "manifestHash": "e" * 64,
            "boundManifestHash": "e" * 64,
            "integrationVersionId": "iv_1",
            "boundIntegrationVersionId": "iv_1",
            "revision": 1,
            "boundRevision": 1,
        },
    }
    result = verify_t0_chain(evidence)
    assert result["ok"] is True
    assert result["decision"] == "passed"
    assert result["releaseEligible"] is False
