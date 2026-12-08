"""Market stats of pipeline imports are recomputed by one background flush (Dec 2026), only for the codes
whose orders changed in a way the stats read, and results equal the direct recompute."""
from datetime import datetime

import pytest
import pytest_asyncio


@pytest_asyncio.fixture
async def sdb():
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.fx_rate import FxRate, FxRateHistory
    from app.models.market_stats import WatchMarketStats
    from app.models.order import Order
    from app.models.watch import Watch
    from app.models.whatsapp_import import ExtractedWatchListing, WhatsAppImport

    client = AsyncMongoMockClient()
    await init_beanie(database=client["deferred_stats"],
                      document_models=[Order, Watch, WhatsAppImport, ExtractedWatchListing, FxRate,
                                       FxRateHistory, WatchMarketStats])
    import app.services.fx as fx
    from app.services import market_stats as ms

    fx._cache = None
    ms._dirty.clear()
    ms._flush_state["running"] = False
    await Watch(brand="Rolex", model="Sub", reference="126610LN", ws_code="126610LN", dealer_id="x",
                status="active").insert()
    await Watch(brand="Rolex", model="DJ", reference="126334", ws_code="126334 Blue", dealer_id="x",
                status="active").insert()
    yield client
    ms._dirty.clear()
    ms._flush_state["running"] = False
    fx._cache = None


def _row(code="126610LN", phone="+85212345678", price="105.000 HKD", posted="07.12.26 14:25:34", text=None):
    text = text or f"WTS {code} 105k"
    return {"Nachrichten Art": "WTS", "Marke": "Rolex", "WS-Code": code, "Monat/Jahr": "10/26", "Standort": "HK",
            "Zustand": "Unworn", "Bemerkungen": "", "Preis": price, "Nummer": phone, "Gruppe": "G",
            "Nachricht gepostet am": posted,
            "_import": {"match_method": "exact", "source_text": text}}


async def _import(rows, defer=True):
    from app.models.user import User
    from app.services import pipeline

    admin = User.model_construct(email="a@b.c", name="A", role="admin")
    admin.id = "000000000000000000000001"
    return await pipeline.import_rows(rows, admin, "t.csv", "G", defer_stats=defer)


async def _stats(code):
    from app.models.market_stats import WatchMarketStats

    d = await WatchMarketStats.get_motor_collection().find_one({"ws_code": code}, {"_id": 0})
    if d:
        d.pop("computed_at")
    return d


@pytest.mark.asyncio
async def test_imports_defer_to_the_flush_only_while_it_runs(sdb):
    from app.services import market_stats as ms

    await _import([_row()])  # no flush task running: recomputed in the import, as before
    assert await _stats("126610LN") and ms.dirty_count() == 0

    ms._flush_state["running"] = True
    await _import([_row(code="126334 Blue", text="126334 70k", price="70.000 HKD")])
    assert ms.dirty_count() == 1 and await _stats("126334 Blue") is None  # waiting for the flush
    assert await ms.flush_dirty() == 1 and ms.dirty_count() == 0
    assert (await _stats("126334 Blue"))["wts_count"] == 1


@pytest.mark.asyncio
async def test_only_changes_the_stats_read_mark_a_code_dirty(sdb):
    from app.models.order import Order
    from app.services import market_stats as ms

    ms._flush_state["running"] = True
    await _import([_row()])
    assert ms._dirty == {"126610LN"}
    await ms.flush_dirty()

    # the same line again, same post time: last_seen/updated move, the stats' inputs do not
    res = await _import([_row()])
    assert len(res["refreshed_order_ids"]) == 1 and ms.dirty_count() == 0

    # a later post of the line moves created_at, which the stats windows read
    await _import([_row(posted="08.12.26 10:00:00")])
    assert ms._dirty == {"126610LN"}
    await ms.flush_dirty()

    # a new price
    await _import([_row(price="99.000 HKD", posted="09.12.26 10:00:00")])
    assert ms._dirty == {"126610LN"}
    await ms.flush_dirty()

    # an expired offer reposted becomes active again
    await Order.get_motor_collection().update_many({}, {"$set": {"status": "expired"}})
    await _import([_row(price="99.000 HKD", posted="09.12.26 10:00:00")])
    assert ms._dirty == {"126610LN"}


@pytest.mark.asyncio
async def test_deferred_stats_equal_the_direct_recompute(sdb):
    from app.services import market_stats as ms

    rows = [_row(), _row(phone="+85299999999", price="107.000 HKD"), _row(code="126334 Blue", text="x 70k",
                                                                       price="70.000 HKD")]
    await _import(rows, defer=False)
    direct = {c: await _stats(c) for c in ("126610LN", "126334 Blue")}

    from app.models.market_stats import WatchMarketStats
    await WatchMarketStats.find_all().delete()
    ms.mark_dirty(["126610LN", "126334 Blue"])
    await ms.flush_dirty()  # MARKET_STATS_RECOMPUTE_PROCESS default would spawn: force the in-process path
    deferred = {c: await _stats(c) for c in ("126610LN", "126334 Blue")}
    assert direct == deferred and direct["126610LN"]["wts_count"] == 2


@pytest.mark.asyncio
async def test_failed_flush_keeps_the_codes(sdb, monkeypatch):
    from app.services import market_stats as ms

    async def boom(codes):
        raise RuntimeError("db gone")

    monkeypatch.setattr(ms, "_recompute_off_loop", boom)
    ms.mark_dirty(["A", "B"])
    assert await ms.flush_dirty() == 0
    assert ms._dirty == {"A", "B"}
    ms.mark_dirty(["C"])
    monkeypatch.undo()
    # shutdown flush writes what is waiting and stops deferring
    ms._flush_state["running"] = True
    await ms.shutdown_flush()
    assert ms.dirty_count() == 0 and not ms.deferral_active()


@pytest.mark.asyncio
async def test_sync_recompute_equals_the_async_one(sdb):
    import mongomock

    from app.models.market_stats import WatchMarketStats
    from app.models.order import Order
    from app.models.watch import Watch
    from app.services import fx
    from app.services import market_stats as ms

    await _import([_row(), _row(phone="+85299999999", price="107.000 HKD"),
                   _row(code="126334 Blue", text="x 70k", price="70.000 HKD")], defer=False)
    expected = {c: await _stats(c) for c in ("126610LN", "126334 Blue")}

    sync_db = mongomock.MongoClient()["s"]
    sync_db["orders"].insert_many(await Order.get_motor_collection().find({}).to_list(None))
    sync_db["watches"].insert_many(await Watch.get_motor_collection().find({}).to_list(None))
    names = {"orders": "orders", "watches": "watches", "stats": "stats"}
    n = ms.recompute_codes_sync(sync_db, names, ["126334 Blue", "126610LN"], await fx.load_rates(),
                                datetime.utcnow())
    assert n == 2
    got = {}
    for c in expected:
        d = sync_db["stats"].find_one({"ws_code": c}, {"_id": 0})
        d.pop("computed_at")
        got[c] = d
    assert got == expected
    assert await WatchMarketStats.find_all().count() == 2


@pytest.mark.asyncio
async def test_stored_spellings_cache_still_finds_a_code_that_got_its_first_order_meanwhile(sdb):
    from app.api.v1.endpoints import whatsapp
    from app.models.order import Order

    whatsapp._SPELLING_CACHE.clear()
    await _import([_row()], defer=False)
    first = await whatsapp._stored_spellings(Order, {"status": "active"}, {"126610LN", "126334 BLUE"},
                                             cache_seconds=60, known=())
    assert first == ["126610LN"]
    # an order for another code appears while the cache is fresh; the catalog spelling is passed as known
    await _import([_row(code="126334 Blue", text="x 70k", price="70.000 HKD")], defer=False)
    cached = await whatsapp._stored_spellings(Order, {"status": "active"}, {"126610LN", "126334 BLUE"},
                                              cache_seconds=60, known=("126334 Blue",))
    assert sorted(cached) == ["126334 Blue", "126610LN"]
    # without cache the distinct is read again
    fresh = await whatsapp._stored_spellings(Order, {"status": "active"}, {"126610LN", "126334 BLUE"})
    assert sorted(fresh) == ["126334 Blue", "126610LN"]
    whatsapp._SPELLING_CACHE.clear()
