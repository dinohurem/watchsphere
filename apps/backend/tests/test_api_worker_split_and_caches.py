"""PROCESS_ROLE split (API never runs the pipeline), the brand list cache, the shared book
summary and the startup market warm-up."""
import asyncio

import pytest


def test_api_role_never_starts_processing(monkeypatch):
    from app.core.config import settings
    from app.services import pipeline

    started = []
    monkeypatch.setattr(pipeline, "_drain_received", lambda: started.append(1) or asyncio.sleep(0))
    monkeypatch.setattr(pipeline, "_drain_task", None)
    monkeypatch.setattr(settings, "PROCESS_ROLE", "api")

    async def run():
        pipeline.kick_processing()
    asyncio.run(run())
    assert started == [] and pipeline._drain_task is None
    for role in ("worker", "all"):
        monkeypatch.setattr(settings, "PROCESS_ROLE", role)
        assert pipeline.runs_pipeline() is True


def test_worker_poll_kicks_when_uploads_wait(monkeypatch):
    from app.services import pipeline

    class Coll:
        async def find_one(self, q, proj):
            return {"_id": 1}

    class Upload:
        @staticmethod
        def get_motor_collection():
            return Coll()

    import app.models.pipeline as models
    monkeypatch.setattr(models, "PipelineUpload", Upload)
    monkeypatch.setattr(pipeline, "QUEUE_POLL_SECONDS", 0)
    kicked = []
    monkeypatch.setattr(pipeline, "kick_processing", lambda: kicked.append(1))

    async def run():
        task = asyncio.create_task(pipeline.queue_poll_loop())
        await asyncio.sleep(0.01)
        task.cancel()
    asyncio.run(run())
    assert kicked


@pytest.mark.asyncio
async def test_brand_list_is_cached_and_matches_exact_or_any_case(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.api.v1.endpoints import market_browse as mb
    from app.models.watch import Watch, WatchStatus

    client = AsyncMongoMockClient()
    await init_beanie(database=client["brandcache"], document_models=[Watch])
    for i in range(3):
        await Watch(brand="Rolex", model="Sub", reference=f"R{i}", ws_code=f"R{i}", dealer_id="d",
                    status=WatchStatus.ACTIVE, order_count=i).insert()

    async def no_rank(*a, **k):
        return []
    monkeypatch.setattr(mb, "_signal_codes", no_rank)
    calls = []
    real = mb._brand_ranked_ids

    async def counting(*a):
        calls.append(a)
        return await real(*a)
    monkeypatch.setattr(mb, "_brand_ranked_ids", counting)

    async def no_cards(watches):
        return [{"ws_code": w.ws_code} for w in watches]
    monkeypatch.setattr(mb, "cards_for_watches", no_cards)
    args = dict(signal=None, direction=None, collection=None, model=None, reference=None,
                limit=40, offset=0, current_user=None)
    first = await mb.market_cards(brand="Rolex", **args)
    again = await mb.market_cards(brand="Rolex", **args)
    assert [c["ws_code"] for c in first["items"]] == ["R2", "R1", "R0"] == [c["ws_code"] for c in again["items"]]
    assert len(calls) == 1  # second request from the cache
    lower = await mb.market_cards(brand="rolex", **args)  # case-insensitive fallback
    assert lower["total"] == 3


@pytest.mark.asyncio
async def test_book_summary_is_computed_once_for_both_sides(monkeypatch):
    from app.api.v1.endpoints import orders

    n = []

    async def summary(ws_code, watch):
        n.append(ws_code)
        await asyncio.sleep(0.01)
        return {"wts_count_all_time": 1}
    monkeypatch.setattr(orders, "_book_summary", summary)
    a, b = await asyncio.gather(orders._cached_book_summary("X", None), orders._cached_book_summary("X", None))
    c = await orders._cached_book_summary("X", None)
    assert a == b == c and n == ["X"]


@pytest.mark.asyncio
async def test_warmup_requests_every_grid(monkeypatch):
    from app.api.v1.endpoints import market_browse as mb
    from app.services import market_warmup

    seen = []

    async def cards(**kw):
        seen.append((kw.get("signal"), kw.get("direction"), kw.get("brand"), kw.get("offset")))
        return {"items": []}

    async def tabs(current_user=None):
        return ["Rolex", "Patek Philippe"]
    monkeypatch.setattr(mb, "market_cards", cards)
    monkeypatch.setattr(mb, "brand_tabs", tabs)
    result = await market_warmup.warm_market_caches(start_delay=0)
    assert result == {"done": 6 * 2 + 2 + 2, "failed": 0}
    assert ("above_retail", "least", None, 0) in seen and (None, None, "Patek Philippe", 0) in seen
