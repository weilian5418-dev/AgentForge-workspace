"""D19 isolation guards — never auto-migrate business DBs."""

from __future__ import annotations

import os

import pytest

from agentforge.core.config import Settings


@pytest.mark.integration
def test_explicit_test_db_required_for_destructive_ops() -> None:
    """Destructive restore/migrate paths must see an explicit test DSN.

    If AGENTFORGE_TEST_DATABASE_URL is unset, the suite must not invent a
    business-DB target or auto-upgrade whatever is in .env.
    """
    test_url = os.environ.get("AGENTFORGE_TEST_DATABASE_URL")
    settings = Settings()
    if test_url is None:
        pytest.skip("AGENTFORGE_TEST_DATABASE_URL not set — refusing business-DB drills")
    # When set, it must not silently equal an unmarked production-looking name.
    assert "postgresql" in test_url
    if settings.database_url is not None:
        prod = settings.database_url.get_secret_value()
        if prod == test_url and "test" not in test_url.lower() and "drill" not in test_url.lower():
            pytest.fail(
                "TEST database URL equals configured DATABASE_URL without test/drill marker"
            )


@pytest.mark.integration
def test_expected_revision_is_d19_head() -> None:
    assert Settings().expected_alembic_revision == "20261115_0030"
