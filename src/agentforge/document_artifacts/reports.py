"""Document validation report helpers and finding-set hashing (D13)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from agentforge.contracts.common import dump_contract
from agentforge.contracts.documents import DocumentCheckOutcome

IMPLEMENTATION_FINGERPRINT = "agentforge-document-validators@d13-1"


def outcome_to_evidence(outcome: DocumentCheckOutcome) -> list[str]:
    refs = list(outcome.evidence_refs)
    codes = sorted({f.code for f in outcome.findings})
    if codes:
        refs.append("findings:" + ",".join(codes[:32]))
    return refs


def finding_set_hash(outcome: DocumentCheckOutcome) -> str:
    payload = {
        "findings": [dump_contract(f) for f in outcome.findings],
        "coverage": [dump_contract(c) for c in outcome.coverage],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def coverage_hash(outcome: DocumentCheckOutcome) -> str:
    payload = [dump_contract(c) for c in outcome.coverage]
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def map_status_for_legacy_report(status: str) -> str:
    """artifact_validation_reports currently persist passed|failed|not_run."""
    if status == "blocked":
        return "not_run"
    if status in {"passed", "failed", "not_run"}:
        return status
    return "failed"


def report_fingerprint(
    *,
    candidate_id: str,
    content_hash: str,
    contract_hash: str,
    validator_id: str,
    validator_version: str,
    config_hash: str,
    bundle_hash: str | None,
    environment_fingerprint: str,
    implementation_fingerprint: str = IMPLEMENTATION_FINGERPRINT,
) -> str:
    payload: dict[str, Any] = {
        "candidateId": candidate_id,
        "contentHash": content_hash,
        "contractHash": contract_hash,
        "validatorId": validator_id,
        "validatorVersion": validator_version,
        "configHash": config_hash,
        "bundleHash": bundle_hash,
        "environmentFingerprint": environment_fingerprint,
        "implementationFingerprint": implementation_fingerprint,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()
