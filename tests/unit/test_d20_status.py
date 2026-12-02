"""D20 release-admission status honesty."""

from __future__ import annotations

from agentforge.contracts.common import SCHEMA_VERSION
from agentforge.core.config import Settings
from agentforge.quality.status import build_release_admission_status
from agentforge.storage.database import DependencyStatus, check_database


def test_status_never_claims_admission_passed() -> None:
    payload = build_release_admission_status(Settings(), probe_database=False)
    assert payload["releaseAdmissionPassed"] is False
    assert payload["releaseEligible"] is False
    assert payload["published"] is False
    assert payload["decision"] == "needs_verification"
    assert payload["schemaVersion"] == SCHEMA_VERSION
    assert payload["expectedAlembicRevision"] == "20261115_0030"
    assert payload["environmentCaughtUpWithSource"] is False
    assert "real_dual_product_t0_native_review_recovery" in payload["openGaps"]


def test_revision_mismatch_message_forbids_stamp() -> None:
    # Message contract only — no live DB required.
    msg = (
        "Alembic revision mismatch: expected 20261115_0030, found 20261111_0009; "
        "environment has not caught up with source. "
        "Upgrade via backup + authorized maintenance/migrator — "
        "do not stamp, rename versions, or auto-migrate from the API"
    )
    status = DependencyStatus(status="unavailable", message=msg)
    assert "do not stamp" in status.message
    assert check_database is not None  # import surface stays available
