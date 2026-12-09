"""Spend per AI step, and the caches of AI matching and image analysis (Dec 2026: the AI budget of
$15 a day ran out around midday; the two uncached steps were the biggest spenders)."""
import json
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.services import ai_budget, ai_credit, ai_review
from app.services import vision_matching as vm
from app.services import wtb_wts_service as gen

USAGE = SimpleNamespace(prompt_tokens=1000, completion_tokens=100)

WATCHES = {
    "a": {"ws_code": "A", "brand": "Rolex", "model": "GMT", "reference": "126710BLRO", "dial": "black",
          "bracelet": "Jubilee"},
    "b": {"ws_code": "B", "brand": "Rolex", "model": "GMT", "reference": "126710BLNR", "dial": "black",
          "bracelet": "Oyster"},
    "z": {"ws_code": "Z", "brand": "Rolex", "model": "Sub", "reference": "124060"},
}
INDEX = {"by_ws_code": WATCHES}


class FakeClient:
    """OpenAI stand-in. `reply(prompt)` returns the message content; it counts calls and answers with usage."""

    def __init__(self, reply, finish="stop", error=None):
        self.reply, self.finish, self.error, self.calls, self.prompts = reply, finish, error, 0, []
        self.chat = SimpleNamespace(completions=self)

    async def create(self, **kw):
        self.calls += 1
        content = kw["messages"][-1]["content"]
        prompt = content if isinstance(content, str) else content[0]["text"]
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason=self.finish, message=SimpleNamespace(content=self.reply(prompt)))],
            usage=USAGE)


def match_reply(ws="A", conf=95):
    def reply(prompt):
        idx = re.findall(r"^\[(\d+)\]", prompt, re.M)
        return json.dumps([{"index": int(i), "ws_code": ws, "brand": "Rolex", "model": "GMT",
                            "suggested_ws_code": ws or "", "confidence": conf, "in_catalog": ws is not None}
                           for i in idx])
    return reply


@pytest_asyncio.fixture
async def env(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    import openai
    from app.core.config import settings
    from app.models.watch import Watch

    db = AsyncMongoMockClient()["spend_caches_test"]
    await init_beanie(database=db, document_models=[Watch])
    ai_credit.reset()
    ai_budget.reset()
    gen._match_cache.reset()
    vm._vision_cache.reset()
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test")
    monkeypatch.setattr(settings, "AI_DAILY_BUDGET_USD", 15.0)
    monkeypatch.setattr(gen, "AI_RETRY_DELAY", 0)
    holder = SimpleNamespace(client=None, db=db, mp=monkeypatch)
    monkeypatch.setattr(openai, "AsyncOpenAI", lambda **kw: holder.client)
    yield holder
    ai_credit.reset()
    ai_budget.reset()


def line(i, content="126710 blro jub n11 hkd 120k", cands=("A", "B")):
    return {"index": i, "content": content, "brand_hint": "Rolex", "candidates": list(cands)}


# --- spend per step --------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_spend_per_step_adds_up_to_the_totals(env):
    u = SimpleNamespace(prompt_tokens=1000, completion_tokens=100,
                        prompt_tokens_details=SimpleNamespace(cached_tokens=400))
    await ai_budget.record("gpt-6-sol", u, "review")
    await ai_budget.record("gpt-6-luna", u, "verify")
    await ai_budget.record("gpt-6-luna", u, "match")
    await ai_budget.record("gpt-6-luna", u, "match")
    await ai_budget.record("gpt-6-luna", u, "image")
    await ai_budget.record("gpt-6-luna", u)  # a call site that names no step
    doc = await env.db[ai_budget.COLLECTION].find_one({"_id": datetime.utcnow().strftime("%Y-%m-%d")})
    assert doc["calls"] == 6 and doc["input_tokens"] == 6000 and doc["cached_tokens"] == 2400
    for group in ("by_step", "by_model"):
        part = doc[group]
        for field in ("calls", "input_tokens", "cached_tokens", "output_tokens"):
            assert sum(v[field] for v in part.values()) == doc[field], (group, field)
        assert sum(v["cost_usd"] for v in part.values()) == pytest.approx(doc["cost_usd"])
    assert doc["by_step"]["match"]["calls"] == 2 and doc["by_step"]["other"]["calls"] == 1
    assert doc["by_model"]["gpt-6-sol"]["calls"] == 1 and doc["by_model"]["gpt-6-luna"]["calls"] == 5
    assert doc["by_step"]["review"]["cost_usd"] == pytest.approx(doc["by_model"]["gpt-6-sol"]["cost_usd"])


@pytest.mark.asyncio
async def test_old_documents_without_step_figures_still_read(env):
    day = "2026-12-01"
    await env.db[ai_budget.COLLECTION].insert_one(
        {"_id": day, "calls": 3, "cost_usd": 1.5, "by_model": {"gpt-6-luna": {"calls": 3, "cost_usd": 1.5}}})
    assert await ai_budget.spend_for(day) == 1.5
    b = await ai_budget.breakdown_for(day)
    assert b["by_step"] == {} and b["by_model"]["gpt-6-luna"]["calls"] == 3
    assert ai_budget.breakdown_line(b["by_step"]) == ""
    # a new call on a day that already has an old-format document adds the new fields next to the old ones
    await env.db[ai_budget.COLLECTION].update_one({"_id": day}, {"$set": {"x": 1}})
    assert await ai_budget.breakdown_for("2020-01-01") == {"by_step": {}, "by_model": {}}
    assert ai_budget.breakdown_line({"match": {"calls": 2, "cost_usd": 0.5}, "image": {"calls": 1, "cost_usd": 1.0}}) \
        == "image $1.00 (1 calls), match $0.50 (2 calls)"


@pytest.mark.asyncio
async def test_each_call_site_reports_its_own_step(env):
    async def steps():
        doc = await env.db[ai_budget.COLLECTION].find_one({"_id": datetime.utcnow().strftime("%Y-%m-%d")})
        return {k: v["calls"] for k, v in (doc or {}).get("by_step", {}).items()}

    env.client = FakeClient(match_reply())
    await gen.batch_ai_match([line(0)], INDEX)
    assert await steps() == {"match": 1}

    await gen._request_json_array(FakeClient(lambda p: '[{"index": 0}]'), "prompt", "AI verification")
    assert await steps() == {"match": 1, "verify": 1}

    await vm._vision_call(FakeClient(lambda p: '{"ws_code": null}'), "p", ["data:image/jpeg;base64,AA"], [])
    assert await steps() == {"match": 1, "verify": 1, "image": 1}

    review = FakeClient(lambda p: json.dumps({"decisions": [
        {"id": i, "ws_code": "A", "sure": True, "reason": "ok", "alias": None}
        for i in re.findall(r'<listing id="([^"]+)">', p)]}))
    env.mp.setattr(ai_review, "make_clients", lambda: {"openai": review})
    env.mp.setattr(ai_review.settings, "AI_REVIEW_PROVIDER", "openai")
    env.mp.setattr(ai_review.settings, "AI_REVIEW_PASSES", 1)
    await ai_review.review_rows([{"id": "1", "text": "126710", "candidates": [{"ws_code": "A"}], "mode": "WTS",
                                  "sender": "1"}])
    assert await steps() == {"match": 1, "verify": 1, "image": 1, "review": 1}


@pytest.mark.asyncio
async def test_daily_report_shows_spend_by_step(env):
    await ai_budget.record("gpt-6-luna", USAGE, "match")
    b = await ai_budget.breakdown_for(datetime.utcnow().strftime("%Y-%m-%d"))
    assert ai_budget.breakdown_line(b["by_step"]).startswith("match $")


# --- AI matching cache -------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_matching_hit_skips_the_call_and_flows_like_a_fresh_answer(env):
    env.client = FakeClient(match_reply("A"))
    fresh = await gen.batch_ai_match([line(0), line(1, "126710 blnr oys n11 hkd 130k")], INDEX)
    assert env.client.calls == 1 and len(fresh) == 2

    again = await gen.batch_ai_match([line(5), line(6, "126710 blnr oys n11 hkd 130k")], INDEX)
    assert env.client.calls == 1  # both from the cache
    assert [{**r, "index": 0} for r in again] == [{**r, "index": 0} for r in fresh]
    assert {r["index"] for r in again} == {5, 6}
    assert again[0]["watch"]["ws_code"] == "A" and again[0]["in_catalog"] is True


@pytest.mark.asyncio
async def test_matching_only_misses_are_sent_and_logged(env, caplog):
    env.client = FakeClient(match_reply("A"))
    await gen.batch_ai_match([line(0)], INDEX)
    caplog.set_level("INFO")
    out = await gen.batch_ai_match([line(0), line(1, "something new")], INDEX)
    assert env.client.calls == 2 and len(out) == 2
    sent_prompt = env.client.prompts[-1]
    assert "something new" in sent_prompt and "126710 blro jub" not in sent_prompt.split("UNMATCHED LINES:")[1]
    assert "AI matching: 2 lines, 1 from cache, 1 sent" in caplog.text


@pytest.mark.asyncio
async def test_matching_key_depends_on_candidates_text_and_model(env):
    env.client = FakeClient(match_reply("A"))
    await gen.batch_ai_match([line(0)], INDEX)
    n = env.client.calls
    await gen.batch_ai_match([line(0, cands=("A", "Z"))], INDEX)             # other candidates
    assert env.client.calls == n + 1
    await gen.batch_ai_match([line(0, "126710 blro jub n11 hkd 121k")], INDEX)  # other text
    assert env.client.calls == n + 2
    from app.core.config import settings
    original = settings.OPENAI_TEXT_MODEL
    env.mp.setattr(settings, "OPENAI_TEXT_MODEL", "other-model")
    await gen.batch_ai_match([line(0)], INDEX)
    assert env.client.calls == n + 3
    env.mp.setattr(settings, "OPENAI_TEXT_MODEL", original)
    # order of the candidates, spacing and case do not matter; a changed catalogue entry does
    before = env.client.calls
    await gen.batch_ai_match([line(0, "126710  BLRO jub N11 hkd 120k", cands=("B", "A"))], INDEX)
    assert env.client.calls == before
    changed = {"by_ws_code": {**WATCHES, "a": {**WATCHES["a"], "aliases": ["gmt pepsi"]}}}
    await gen.batch_ai_match([line(0)], changed)
    assert env.client.calls == before + 1


@pytest.mark.asyncio
async def test_matching_cached_answer_outside_the_candidates_is_rejected_like_a_fresh_one(env):
    env.client = FakeClient(match_reply("Z"))  # Z is in the catalogue but not a candidate of the line
    fresh = await gen.batch_ai_match([line(0)], INDEX)
    again = await gen.batch_ai_match([line(0)], INDEX)
    assert env.client.calls == 1
    assert fresh[0]["watch"] is None and again[0]["watch"] is None
    assert again[0]["in_catalog"] is False and again[0]["ws_code"] == "Z"


@pytest.mark.asyncio
async def test_matching_not_sure_answers_are_cached_too(env):
    env.client = FakeClient(match_reply(None, conf=40))
    first = await gen.batch_ai_match([line(0)], INDEX)
    again = await gen.batch_ai_match([line(0)], INDEX)
    assert env.client.calls == 1 and again == first and again[0]["confidence"] == 40


@pytest.mark.asyncio
async def test_matching_failures_truncated_replies_and_budget_skips_are_not_cached(env):
    coll = env.db["ai_match_cache"]
    env.client = FakeClient(match_reply(), error=RuntimeError("boom"))
    assert await gen.batch_ai_match([line(0)], INDEX) == []
    assert await coll.count_documents({}) == 0

    env.client = FakeClient(match_reply(), finish="length")  # salvaged, but cut off by the token limit
    out = await gen.batch_ai_match([line(0)], INDEX)
    assert len(out) == 1 and await coll.count_documents({}) == 0

    env.client = FakeClient(lambda p: "not json at all")
    assert await gen.batch_ai_match([line(0)], INDEX) == []
    assert await coll.count_documents({}) == 0

    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0.0001)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=1_000_000, completion_tokens=0))
    env.client = FakeClient(match_reply())
    assert await gen.batch_ai_match([line(0)], INDEX) == []
    assert env.client.calls == 0 and await coll.count_documents({}) == 0

    # and the next healthy run asks the model again
    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 15.0)
    ai_budget.reset()
    assert len(await gen.batch_ai_match([line(0)], INDEX)) == 1
    assert env.client.calls == 1 and await coll.count_documents({}) == 1


@pytest.mark.asyncio
async def test_matching_cached_answers_are_still_served_over_budget(env):
    env.client = FakeClient(match_reply())
    await gen.batch_ai_match([line(0)], INDEX)
    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0.0001)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=1_000_000, completion_tokens=0))
    out = await gen.batch_ai_match([line(0)], INDEX)
    assert len(out) == 1 and env.client.calls == 1


@pytest.mark.asyncio
async def test_matching_cache_failure_never_fails_the_run(env):
    def boom():
        raise RuntimeError("mongo down")

    env.mp.setattr(gen._match_cache, "_collection", boom)
    env.client = FakeClient(match_reply())
    out = await gen.batch_ai_match([line(0)], INDEX)
    assert len(out) == 1 and env.client.calls == 1


@pytest.mark.asyncio
async def test_new_cache_collections_expire_on_their_own(env):
    env.client = FakeClient(match_reply())
    await gen.batch_ai_match([line(0)], INDEX)
    await vm._vision_call(FakeClient(lambda p: '{"ws_code": null}'), "p", ["data:image/jpeg;base64,AA"], [])
    for name in ("ai_match_cache", "ai_vision_cache"):
        coll = env.db[name]
        info = await coll.index_information()
        ttl = [v for v in info.values() if v["key"] == [("expires_at", 1)]]
        assert ttl and ttl[0]["expireAfterSeconds"] == 0, name
        doc = await coll.find_one({})
        assert timedelta(days=13) < doc["expires_at"] - datetime.utcnow() <= timedelta(days=14)

    # a hit extends the life of the entry
    await env.db["ai_match_cache"].update_many({}, {"$set": {"expires_at": datetime.utcnow() + timedelta(hours=1)}})
    await gen.batch_ai_match([line(0)], INDEX)
    doc = await env.db["ai_match_cache"].find_one({})
    assert doc["expires_at"] - datetime.utcnow() > timedelta(days=13)


# --- image analysis cache ----------------------------------------------------------------------------

IMG = ["data:image/jpeg;base64,AAAA", "data:image/jpeg;base64,BBBB"]
REFS = [("A", "https://x/a.jpg"), ("B", "https://x/b.jpg")]


@pytest.mark.asyncio
async def test_vision_hit_skips_the_call_and_miss_stores(env):
    client = FakeClient(lambda p: '{"ws_code": "A", "confidence": 90}')
    first = await vm._vision_call(client, "question", IMG, REFS, kind="variant")
    assert client.calls == 1 and first == {"ws_code": "A", "confidence": 90}
    assert await env.db["ai_vision_cache"].count_documents({}) == 1
    again = await vm._vision_call(client, "question", IMG, REFS, kind="variant")
    assert client.calls == 1 and again == first


@pytest.mark.asyncio
async def test_vision_could_not_tell_is_cached(env):
    client = FakeClient(lambda p: '{"ws_code": null, "confidence": 20}')
    first = await vm._vision_call(client, "question", IMG, REFS, kind="variant")
    again = await vm._vision_call(client, "question", IMG, REFS, kind="variant")
    assert client.calls == 1 and first == again == {"ws_code": None, "confidence": 20}


@pytest.mark.asyncio
async def test_vision_failures_empty_answers_and_budget_skips_are_not_cached(env):
    coll = env.db["ai_vision_cache"]
    for client in (FakeClient(lambda p: "{}", error=RuntimeError("boom")),
                   FakeClient(lambda p: "   "),
                   FakeClient(lambda p: "not json"),
                   FakeClient(lambda p: '{"ws_code": "A"}', finish="length")):
        await vm._vision_call(client, "question", IMG, REFS, kind="variant")
        assert client.calls == 1 and await coll.count_documents({}) == 0

    env.mp.setattr(ai_review.settings, "AI_DAILY_BUDGET_USD", 0.0001)
    await ai_budget.record("gpt-6-sol", SimpleNamespace(prompt_tokens=1_000_000, completion_tokens=0))
    client = FakeClient(lambda p: '{"ws_code": "A"}')
    assert await vm._vision_call(client, "question", IMG, REFS, kind="variant") is None
    assert client.calls == 0 and await coll.count_documents({}) == 0


@pytest.mark.asyncio
async def test_vision_key_depends_on_photos_candidates_reference_photos_question_and_model(env):
    client = FakeClient(lambda p: '{"ws_code": "A", "confidence": 90}')
    await vm._vision_call(client, "question", IMG, REFS, kind="variant")
    n = 1
    variants = [
        ("question", [IMG[0], "data:image/jpeg;base64,CCCC"], REFS, "variant"),     # other photo bytes
        ("question", IMG[::-1], REFS, "variant"),                                   # other order
        ("question", IMG[:1], REFS, "variant"),                                     # fewer photos
        ("question with candidates A, C", IMG, REFS, "variant"),                    # other candidates
        ("question", IMG, [REFS[0], ("B", "https://x/b2.jpg")], "variant"),         # replaced catalog photo
        ("question", IMG, REFS[:1], "variant"),                                     # other catalog photo set
        ("question", IMG, REFS, "field"),                                           # other question type
    ]
    for prompt, images, refs, kind in variants:
        await vm._vision_call(client, prompt, images, refs, kind=kind)
        n += 1
        assert client.calls == n, (prompt, kind)
    from app.core.config import settings
    original_model = settings.OPENAI_VISION_MODEL
    env.mp.setattr(settings, "OPENAI_VISION_MODEL", "other-vision-model")
    await vm._vision_call(client, "question", IMG, REFS, kind="variant")
    assert client.calls == n + 1
    env.mp.setattr(settings, "OPENAI_VISION_MODEL", original_model)
    await vm._vision_call(client, "question", IMG, REFS, kind="variant")
    assert client.calls == n + 1  # the original entry is still there


@pytest.mark.asyncio
async def test_vision_cache_failure_never_fails_the_call(env):
    def boom():
        raise RuntimeError("mongo down")

    env.mp.setattr(vm._vision_cache, "_collection", boom)
    client = FakeClient(lambda p: '{"ws_code": "A", "confidence": 90}')
    assert await vm._vision_call(client, "q", IMG, REFS, kind="variant") == {"ws_code": "A", "confidence": 90}
    assert client.calls == 1


@pytest.mark.asyncio
async def test_disambiguate_variant_answers_identically_from_the_cache(env):
    cands = [{**WATCHES["a"], "cover_image": "https://x/a.jpg"}, {**WATCHES["b"], "cover_image": "https://x/b.jpg"}]

    def reply(prompt):
        if "describe" in prompt.lower() or "Describe only" in prompt:
            return json.dumps({"dial_colour": "black", "dial_details": [], "bracelet": "jubilee", "bezel": None,
                               "card_reference": None, "card_date": "06/25", "is_watch_photo": True})
        return json.dumps({"ws_code": "A", "confidence": 92, "observed": {}, "reason": "jubilee"})

    client = FakeClient(reply)
    stats = {"calls": 0, "hits": 0, "sent": 0}
    vm.cache_stats.set(stats)
    fresh = await vm.disambiguate_variant(client, "126710 jub", IMG, cands)
    assert fresh["ws_code"] == "A" and fresh["card_month_year"] == "06/25" and client.calls == 2
    again = await vm.disambiguate_variant(client, "126710 jub", IMG, cands)
    assert client.calls == 2 and again == fresh
    assert stats == {"calls": 4, "hits": 2, "sent": 2}

    # the other question type for the same photos is its own entry
    field = FakeClient(lambda p: '{"month_year": "06/25", "confidence": 90, "source": "card"}')
    r1 = await vm.extract_missing_month_year(field, "126710", IMG, "A")
    r2 = await vm.extract_missing_month_year(field, "126710", IMG, "A")
    assert field.calls == 1 and r1 == r2 and r1["month_year"] == "06/25"
