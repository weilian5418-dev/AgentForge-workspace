"""Document semantic / visual review binding (D13; not a format validator)."""

from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import Field

from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText, UtcDateTime

ReviewType = Literal["semantic_support", "visual_quality"]
ReviewVerdict = Literal["supported", "unsupported", "uncertain", "approved", "rejected"]


class DocumentReviewBinding(ContractModel):
    review_type: ReviewType
    candidate_id: OpaqueId
    content_hash: Sha256Hex
    bundle_hash: Sha256Hex | None = None
    render_report_id: OpaqueId | None = None
    page_set_hash: Sha256Hex | None = None
    config_hash: Sha256Hex
    assignment_id: OpaqueId
    legal_responder_refs: list[OpaqueId] = Field(min_length=1, max_length=32)


class DocumentReviewRequest(ContractModel):
    request_id: OpaqueId
    binding: DocumentReviewBinding
    binding_fingerprint: Sha256Hex
    expires_at: UtcDateTime


class DocumentReviewReport(ContractModel):
    request_id: OpaqueId
    binding_fingerprint: Sha256Hex
    reviewer_ref: OpaqueId
    verdict: ReviewVerdict
    note: ShortText | None = None
    created_at: UtcDateTime


def binding_fingerprint(binding: DocumentReviewBinding) -> str:
    payload = binding.model_dump(mode="json", by_alias=True)
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def verify_review_response(
    request: DocumentReviewRequest,
    report: DocumentReviewReport,
) -> None:
    if report.request_id != request.request_id:
        raise ValueError("review response requestId mismatch")
    if report.binding_fingerprint != request.binding_fingerprint:
        raise ValueError("review response binding fingerprint mismatch")
    if report.reviewer_ref not in request.binding.legal_responder_refs:
        raise ValueError("reviewer is not a legal responder for this request")
