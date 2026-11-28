"""Smoke test for World Bank collector — hits the real API."""

import asyncio

import pytest

from core.database import init_db
from sources.worldbank import WorldBankCollector


@pytest.fixture(autouse=True)
def setup_db():
    init_db()


def test_worldbank_collector_runs():
    collector = WorldBankCollector()
    result = asyncio.run(collector.collect())

    assert result.source_id == "worldbank"
    assert result.status == "success"
    assert len(result.opportunities) > 0

    opp = result.opportunities[0]
    assert opp.title
    assert opp.source_id == "worldbank"
