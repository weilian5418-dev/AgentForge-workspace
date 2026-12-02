"""Acceptance tests for the interview demo items API.

These tests describe the *target* behavior. The starter workspace is expected
to fail until Role A (pagination) and Role B (validation) land, plus one
directed rework if review finds a defect.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from items_api.app import create_item, list_items, reset_store_for_tests  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_store() -> None:
    reset_store_for_tests()


def test_create_rejects_empty_name() -> None:
    out = create_item({"name": "", "qty": 1})
    assert out["status"] == "rejected"
    assert out["errorCode"] in {"empty_name", "invalid_name"}


def test_create_rejects_negative_qty() -> None:
    out = create_item({"name": "widget", "qty": -1})
    assert out["status"] == "rejected"
    assert out["errorCode"] in {"invalid_qty", "negative_qty"}


def test_create_accepts_valid_item() -> None:
    out = create_item({"name": "widget", "qty": 2})
    assert out["status"] == "created"
    assert out["item"]["name"] == "widget"
    assert out["item"]["qty"] == 2


def test_list_supports_limit_offset_pagination() -> None:
    for i in range(5):
        assert create_item({"name": f"n{i}", "qty": i})["status"] == "created"
    page = list_items({"limit": 2, "offset": 1})
    assert page["status"] == "ok"
    assert page["total"] == 5
    assert len(page["items"]) == 2
    assert "limit" in page or "offset" in page or "nextOffset" in page
