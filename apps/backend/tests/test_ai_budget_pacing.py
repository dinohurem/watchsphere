"""The AI review (gpt-6-sol) gets a paced share of the daily budget (Dec 2026: it used ~$12 of the
$15 by early morning every day, and verification, matching and image analysis of every later import
ran without AI until midnight)."""
from datetime import datetime

import pytest
import pytest_asyncio

from app.services import ai_budget


@pytest_asyncio.fixture
async def db(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.core.config import settings
    from app.models.watch import Watch

    d = AsyncMongoMockClient()["pacing_test"]
    await init_beanie(database=d, document_models=[Watch])
    ai_budget.reset()
    monkeypatch.setattr(settings, "AI_DAILY_BUDGET_USD", 15.0)
    monkeypatch.setattr(settings, "AI_REVIEW_BUDGET_SHARE", 0.6)
    yield d
    ai_budget.reset()


async def _spent(d, total, review):
    await d[ai_budget.COLLECTION].insert_one({"_id": datetime.utcnow().strftime("%Y-%m-%d"), "cost_usd": total,
                                              "by_step": {"review": {"cost_usd": review}}})


@pytest.mark.parametrize("hour,expected", [(0, 0.375), (5, 2.25), (11, 4.5), (23, 9.0)])
def test_review_allowance_grows_evenly_over_the_day(hour, expected):
    from app.core.config import settings
    assert settings.AI_REVIEW_BUDGET_SHARE == 0.6
    assert ai_budget.review_allowance(15.0, datetime(2026, 12, 10, hour, 0)) == pytest.approx(expected)


@pytest.mark.asyncio
async def test_review_stops_at_its_share_while_cheaper_steps_go_on(db, monkeypatch):
    monkeypatch.setattr(ai_budget, "review_allowance", lambda budget, now=None: 4.0)
    await _spent(db, 5.0, 4.0)
    assert await ai_budget.allowed("review") is False
    for step in (None, "verify", "match", "image"):
        assert await ai_budget.allowed(step) is True


@pytest.mark.asyncio
async def test_review_below_its_share_is_allowed(db, monkeypatch):
    monkeypatch.setattr(ai_budget, "review_allowance", lambda budget, now=None: 4.0)
    await _spent(db, 5.0, 3.9)
    assert await ai_budget.allowed("review") is True


@pytest.mark.asyncio
async def test_total_budget_still_stops_every_step(db, monkeypatch):
    monkeypatch.setattr(ai_budget, "_alert_once", lambda *a: _noop())
    await _spent(db, 15.0, 1.0)
    for step in (None, "review", "verify"):
        assert await ai_budget.allowed(step) is False


async def _noop():
    return None


@pytest.mark.asyncio
async def test_recorded_review_spend_counts_at_once_in_this_process(db, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(ai_budget, "review_allowance", lambda budget, now=None: 0.005)
    assert await ai_budget.allowed("review") is True  # fills the cache
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=1000, completion_tokens=1000), "review")
    assert await ai_budget.allowed("review") is False  # $0.012 > $0.005 without re-reading Mongo
    assert await ai_budget.allowed("verify") is True
