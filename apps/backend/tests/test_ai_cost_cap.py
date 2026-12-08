"""OpenAI cost cap (Dec 2026: $200-250/day): review verdict cache, spend tracking, daily budget."""
import json
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.services import ai_budget, ai_credit, ai_review, pipeline
from app.services import wtb_wts_service as gen

CANDS = [{"ws_code": "A"}, {"ws_code": "B"}]


class FakeOpenAI:
    """Answers every listing id in the prompt: sure A (or unsure), reporting usage."""

    def __init__(self, sure=True, error=None):
        self.sure = sure
        self.error = error
        self.calls = 0
        self.chat = SimpleNamespace(completions=self)

    async def create(self, **kw):
        self.calls += 1
        if self.error:
            raise self.error
        prompt = kw["messages"][-1]["content"]
        ids = re.findall(r'<listing id="([^"]+)">', prompt)
        decisions = [{"id": i, "ws_code": "A" if self.sure else None, "sure": self.sure,
                      "reason": "ok" if self.sure else "unclear", "alias": "Pepsi" if self.sure else None}
                     for i in ids]
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(
                content=json.dumps({"decisions": decisions})))],
            usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=100))


def _rows(n, prefix="5711 steel blue", sender="85291234567", mode="WTS", start=0):
    return [{"id": str(i), "text": f"{prefix} {i}", "candidates": CANDS, "mode": mode, "sender": sender}
            for i in range(start, start + n)]


@pytest_asyncio.fixture
async def env(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.watch import Watch

    database = AsyncMongoMockClient()["cost_cap_test"]
    await init_beanie(database=database, document_models=[Watch])
    ai_credit.reset()
    ai_budget.reset()
    monkeypatch.setattr(ai_review, "_verdict_index_ready", False)
    s = ai_review.settings
    monkeypatch.setattr(s, "OPENAI_API_KEY", "ok")
    monkeypatch.setattr(s, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(s, "AI_REVIEW_PROVIDER", "openai")
    monkeypatch.setattr(s, "AI_REVIEW_PASSES", 1)
    monkeypatch.setattr(s, "AI_DAILY_BUDGET_USD", 15.0)
    client = FakeOpenAI()
    monkeypatch.setattr(ai_review, "make_clients", lambda: {"openai": client})
    yield SimpleNamespace(client=client, db=database, mp=monkeypatch)
    ai_credit.reset()
    ai_budget.reset()


@pytest.mark.asyncio
async def test_cache_hit_skips_the_model_and_gives_the_same_result(env):
    rows = _rows(3)
    first = await ai_review.review_rows(rows)
    assert env.client.calls == 1 and all(d.sure for d in first.values())

    again = await ai_review.review_rows(rows)
    assert env.client.calls == 1  # no new call
    assert again == first
    assert again["0"] == ai_review.ReviewDecision(True, "A", "ok", "Pepsi")


@pytest.mark.asyncio
async def test_unsure_verdicts_are_cached_too(env):
    env.client.sure = False
    first = await ai_review.review_rows(_rows(2))
    again = await ai_review.review_rows(_rows(2))
    assert env.client.calls == 1
    assert again == first and not again["0"].sure and again["0"].reason == "unclear"


@pytest.mark.asyncio
async def test_key_depends_on_sender_mode_text_and_candidates(env):
    await ai_review.review_rows(_rows(1))
    for other in (_rows(1, sender="4915112345"), _rows(1, mode="WTB"), _rows(1, prefix="other line")):
        before = env.client.calls
        await ai_review.review_rows(other)
        assert env.client.calls == before + 1
    before = env.client.calls
    row = _rows(1)
    row[0]["candidates"] = [{"ws_code": "A"}, {"ws_code": "C"}]
    await ai_review.review_rows(row)
    assert env.client.calls == before + 1
    # whitespace and case do not matter
    before = env.client.calls
    row = _rows(1)
    row[0]["text"] = row[0]["text"].upper().replace(" ", "  ")
    await ai_review.review_rows(row)
    assert env.client.calls == before


@pytest.mark.asyncio
async def test_cap_applies_to_cache_misses_only(env):
    env.mp.setattr(ai_review, "MAX_REVIEW_ROWS", 3)
    await ai_review.review_rows(_rows(3))  # 3 cached
    calls = env.client.calls
    out = await ai_review.review_rows(_rows(3) + _rows(3, prefix="new line", start=3))
    assert env.client.calls == calls + 1  # the 3 new rows, nothing was over the cap
    assert all(d.sure for d in out.values()) and len(out) == 6


@pytest.mark.asyncio
async def test_rows_over_the_cap_are_unsure_and_not_cached(env):
    env.mp.setattr(ai_review, "MAX_REVIEW_ROWS", 2)
    out = await ai_review.review_rows(_rows(4))
    over = [d for d in out.values() if "too many rows" in d.reason]
    assert len(over) == 2 and not any(d.sure for d in over)
    assert await env.db["ai_review_cache"].count_documents({}) == 2

    env.mp.setattr(ai_review, "MAX_REVIEW_ROWS", 450)
    calls = env.client.calls
    out = await ai_review.review_rows(_rows(4))
    assert env.client.calls == calls + 1 and all(d.sure for d in out.values())


@pytest.mark.asyncio
async def test_provider_errors_are_not_cached(env):
    env.client.error = RuntimeError("boom")
    out = await ai_review.review_rows(_rows(2))
    assert not any(d.sure for d in out.values())
    assert await env.db["ai_review_cache"].count_documents({}) == 0


@pytest.mark.asyncio
async def test_a_hit_extends_the_expiry(env):
    await ai_review.review_rows(_rows(1))
    coll = env.db["ai_review_cache"]
    soon = datetime.utcnow() + timedelta(hours=1)
    await coll.update_many({}, {"$set": {"expires_at": soon}})
    await ai_review.review_rows(_rows(1))
    doc = await coll.find_one({})
    assert doc["expires_at"] > datetime.utcnow() + timedelta(days=13)

    await coll.update_many({}, {"$set": {"expires_at": datetime.utcnow() - timedelta(seconds=1)}})
    calls = env.client.calls
    await ai_review.review_rows(_rows(1))
    assert env.client.calls == calls + 1  # expired entries are not hits


def test_verification_cache_lasts_14_days():
    assert gen.VERDICT_CACHE_DAYS == 14 and ai_review.VERDICT_CACHE_DAYS == 14


@pytest.mark.asyncio
async def test_usage_is_recorded_per_day_and_priced(env):
    await ai_review.review_rows(_rows(1))
    doc = await env.db[ai_budget.COLLECTION].find_one({"_id": datetime.utcnow().strftime("%Y-%m-%d")})
    assert doc["calls"] == 1 and doc["input_tokens"] == 1000 and doc["output_tokens"] == 100
    assert doc["cost_usd"] == pytest.approx(1000 * 2.0 / 1e6 + 100 * 10.0 / 1e6)
    assert doc["by_model"]["gpt-6-sol"]["calls"] == 1


@pytest.mark.asyncio
async def test_pricing_cached_input_and_unknown_models(env):
    usage = SimpleNamespace(prompt_tokens=1000, completion_tokens=0,
                            prompt_tokens_details=SimpleNamespace(cached_tokens=500))
    assert ai_budget.cost_usd("gpt-6-luna", usage) == pytest.approx((500 * 0.10 + 500 * 0.10 * 0.1) / 1e6)
    # unknown model = the most expensive known one (gpt-6-sol)
    assert ai_budget.cost_usd("gpt-9", SimpleNamespace(prompt_tokens=1000, completion_tokens=100)) == \
        pytest.approx(ai_budget.cost_usd("gpt-6-sol", SimpleNamespace(prompt_tokens=1000, completion_tokens=100)))
    # Anthropic style usage (cache reads are not part of input_tokens)
    a = SimpleNamespace(input_tokens=100, output_tokens=10, cache_read_input_tokens=400)
    assert ai_budget.cost_usd("gpt-6-sol", a) == pytest.approx((100 * 2.0 + 400 * 2.0 * 0.1 + 10 * 10.0) / 1e6)


@pytest.mark.asyncio
async def test_record_never_raises(env, monkeypatch):
    def boom():
        raise RuntimeError("mongo down")

    monkeypatch.setattr(ai_budget, "_collection", boom)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=1, completion_tokens=1))
    await ai_budget.record("gpt-6-sol", None)


@pytest.mark.asyncio
async def test_budget_reached_stops_model_calls_and_sends_rows_to_unsure(env):
    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0.001)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=10_000, completion_tokens=0))  # $0.02
    out = await ai_review.review_rows(_rows(20))
    assert env.client.calls == 0
    assert len(out) == 20 and not any(d.sure for d in out.values())
    assert {d.reason for d in out.values()} == {"Not reviewed by the AI: daily AI budget reached"}
    assert await env.db["ai_review_cache"].count_documents({}) == 0  # never cached


@pytest.mark.asyncio
async def test_cached_rows_are_still_served_when_the_budget_is_reached(env):
    await ai_review.review_rows(_rows(2))
    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0.0001)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=10_000, completion_tokens=0))
    calls = env.client.calls
    out = await ai_review.review_rows(_rows(2) + _rows(1, prefix="brand new", start=2))
    assert env.client.calls == calls
    assert out["0"].sure and out["1"].sure and not out["2"].sure
    assert out["2"].reason == ai_budget.BUDGET_REASON


@pytest.mark.asyncio
async def test_budget_stops_mid_run_between_batches(env):
    # the budget is checked before every call: after the first batch spends past it, the rest stop
    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0.003)
    env.mp.setattr(ai_review.settings, "AI_REVIEW_CONCURRENCY", 1)
    out = await ai_review.review_rows(_rows(ai_review.BATCH_SIZE * 3))  # each call costs ~$0.003
    assert env.client.calls == 1
    assert sum(d.sure for d in out.values()) == ai_review.BATCH_SIZE
    assert sum(d.reason == ai_budget.BUDGET_REASON for d in out.values()) == ai_review.BATCH_SIZE * 2


@pytest.mark.asyncio
async def test_budget_does_not_pause_the_pipeline(env):
    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0.001)
    env.mp.setattr(pipeline.settings if hasattr(pipeline, "settings") else ai_review.settings,
                   "PIPELINE_PAUSE_DATA_MB", 0)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=10_000, completion_tokens=0))
    assert not await ai_budget.allowed()
    assert pipeline.ai_blocked_provider() is None
    assert await pipeline.pause_reason() is None
    pipeline._raise_if_ai_exhausted()  # does not raise ProcessingPaused


@pytest.mark.asyncio
async def test_budget_zero_disables_the_cap(env):
    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=100_000_000, completion_tokens=0))
    assert await ai_budget.allowed()
    out = await ai_review.review_rows(_rows(2))
    assert env.client.calls == 1 and all(d.sure for d in out.values())


@pytest.mark.asyncio
async def test_verification_and_matching_requests_skip_the_call_when_over_budget(env):
    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0.001)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=10_000, completion_tokens=0))
    client = FakeOpenAI()
    assert await gen._request_json_array(client, "prompt", "AI verification") == ([], False)
    assert client.calls == 0

    from app.services import vision_matching
    assert await vision_matching._vision_call(client, "p", ["data:image/png;base64,x"], []) is None
    assert client.calls == 0


@pytest.mark.asyncio
async def test_verification_records_usage(env):
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: _json_array_reply())))
    items, truncated = await gen._request_json_array(client, "prompt", "AI verification")
    assert items == [{"index": 0}] and not truncated
    doc = await env.db[ai_budget.COLLECTION].find_one({"_id": datetime.utcnow().strftime("%Y-%m-%d")})
    assert doc["by_model"]["gpt-6-luna"]["calls"] == 1


async def _json_array_reply():
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='[{"index": 0}]'))],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=10))


@pytest.mark.asyncio
async def test_admins_get_one_email_the_first_time_the_budget_is_reached(env):
    sent = []

    async def fake_send(lines, title="", subject=""):
        sent.append(subject)
        return 1

    from app.services import pipeline_alert
    env.mp.setattr(pipeline_alert, "_send", fake_send)
    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0.001)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=10_000, completion_tokens=0))
    for _ in range(3):
        assert not await ai_budget.allowed()
    assert sent == ["WatchSphere – daily AI budget reached"]

    ai_budget.reset()  # another process / restart the same day: the Mongo claim stops a second mail
    assert not await ai_budget.allowed()
    assert len(sent) == 1
