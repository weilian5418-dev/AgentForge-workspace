from agentforge.storage.base import Base
from agentforge.storage.models import (
    APP_BASELINE_TABLES,
    APP_V14_TABLES,
    APP_V15_DOCUMENT_TABLES,
    APP_V15_RETRIEVAL_TABLES,
    APP_V15_TEMPLATE_TABLES,
    APP_V16_MCP_TABLES,
    APP_V17_BUILTIN_TABLES,
    APP_V18_EVIDENCE_TABLES,
    APP_V18_LIFECYCLE_TABLES,
)


def test_baseline_models_cover_existing_app_tables() -> None:
    table_names = {table.name for table in Base.metadata.tables.values()}
    expected = (
        set(APP_BASELINE_TABLES)
        | set(APP_V14_TABLES)
        | set(APP_V15_DOCUMENT_TABLES)
        | set(APP_V15_RETRIEVAL_TABLES)
        | set(APP_V15_TEMPLATE_TABLES)
        | set(APP_V16_MCP_TABLES)
        | set(APP_V17_BUILTIN_TABLES)
        | set(APP_V18_EVIDENCE_TABLES)
        | set(APP_V18_LIFECYCLE_TABLES)
    )
    assert table_names == expected
    app_tables = {table.name for table in Base.metadata.tables.values() if table.schema == "app"}
    index_tables = {
        table.name for table in Base.metadata.tables.values() if table.schema == "index"
    }
    assert app_tables == (
        set(APP_BASELINE_TABLES)
        | set(APP_V14_TABLES)
        | set(APP_V15_DOCUMENT_TABLES)
        | (
            set(APP_V15_RETRIEVAL_TABLES)
            - {"retrieval_files", "retrieval_chunks", "retrieval_symbols"}
        )
        | set(APP_V15_TEMPLATE_TABLES)
        | set(APP_V16_MCP_TABLES)
        | set(APP_V17_BUILTIN_TABLES)
        | set(APP_V18_EVIDENCE_TABLES)
        | set(APP_V18_LIFECYCLE_TABLES)
    )
    assert index_tables == {"retrieval_files", "retrieval_chunks", "retrieval_symbols"}
