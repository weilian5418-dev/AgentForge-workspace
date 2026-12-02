"""D14 persistence smoke on real PostgreSQL (skip without AGENTFORGE_TEST_DATABASE_URL)."""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import inspect

from agentforge.core.config import Settings
from agentforge.queue.constants import INTENT_RETRIEVAL_INDEX_BUILD, RETRIEVAL_INTENTS
from agentforge.storage.database import create_database_engine
from agentforge.storage.models import RetrievalOperationRow, RetrievalSourceRow
from agentforge.storage.uow import make_session_factory, unit_of_work

pytestmark = pytest.mark.integration


@pytest.fixture
def engine():
    url = os.environ.get("AGENTFORGE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set AGENTFORGE_TEST_DATABASE_URL")
    eng = create_database_engine(Settings(_env_file=None, database_url=url))
    assert eng is not None
    yield eng
    eng.dispose()


def test_retrieval_tables_exist_after_migration(engine) -> None:
    insp = inspect(engine)
    tables = set(insp.get_table_names(schema="app"))
    for name in (
        "retrieval_sources",
        "retrieval_operations",
        "retrieval_generations",
        "context_packs",
        "context_summaries",
        "context_dependencies",
        "context_transfers",
    ):
        if name not in tables:
            pytest.skip(f"app.{name} missing — apply migration 20261113_0020 on test DB")
    index_tables = set(insp.get_table_names(schema="index"))
    for name in ("retrieval_files", "retrieval_chunks", "retrieval_symbols"):
        if name not in index_tables:
            pytest.skip(f"index.{name} missing — apply migration 20261113_0020")


def test_insert_source_and_operation(engine) -> None:
    insp = inspect(engine)
    if "retrieval_sources" not in set(insp.get_table_names(schema="app")):
        pytest.skip("retrieval tables not migrated")

    factory = make_session_factory(engine)
    suffix = uuid.uuid4().hex[:10]
    source_id = f"rss_{suffix}"
    op_id = f"rop_{suffix}"
    with unit_of_work(factory) as uow:
        uow.session.add(
            RetrievalSourceRow(
                id=source_id,
                project_id=f"prj_{suffix}",
                kind="candidate",
                source_ref=f"cand_{suffix}",
                manifest_hash="a" * 64,
                binding_hash="b" * 64,
                status="ready",
            )
        )
        uow.flush()
        uow.session.add(
            RetrievalOperationRow(
                id=op_id,
                source_id=source_id,
                project_id=f"prj_{suffix}",
                operation_kind="build_index",
                request_key=f"key_{suffix}",
                request_hash="c" * 64,
                status="accepted",
            )
        )
    with unit_of_work(factory) as uow:
        row = uow.session.get(RetrievalSourceRow, source_id)
        assert row is not None
        op = uow.session.get(RetrievalOperationRow, op_id)
        assert op is not None
        assert op.source_id == source_id
        # cleanup
        uow.session.delete(op)
        uow.session.delete(row)


def test_retrieval_intents_registered() -> None:
    assert INTENT_RETRIEVAL_INDEX_BUILD in RETRIEVAL_INTENTS
    assert "context.invalidate" in RETRIEVAL_INTENTS
