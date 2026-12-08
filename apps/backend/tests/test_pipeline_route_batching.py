"""The routing step reads and writes in batches (perf, Dec 2026): each batched path must give the
result the per-row code gave, and the number of database calls must not grow with the rows."""
from datetime import datetime, timedelta

import pytest
import pytest_asyncio


@pytest_asyncio.fixture
async def rdb():
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.fx_rate import FxRate, FxRateHistory
    from app.models.market_stats import WatchMarketStats
    from app.models.order import Order
    from app.models.pipeline import AliasSuggestion, PipelineItem
    from app.models.watch import Watch
    from app.models.whatsapp_import import ExtractedWatchListing, WhatsAppImport

    client = AsyncMongoMockClient()
    await init_beanie(
        database=client["route_batching"],
        document_models=[Order, Watch, WhatsAppImport, ExtractedWatchListing, FxRate, FxRateHistory,
                         WatchMarketStats, PipelineItem, AliasSuggestion],
    )
    import app.services.fx as fx

    fx._cache = None
    yield client
    fx._cache = None


def _order(**kw):
    from app.models.order import Order, OrderStatus, OrderType

    base = dict(order_type=OrderType.SELL, brand="Rolex", model="M", reference="126610LN", price=90000,
                currency="HKD", usd_price=11500.0, user_id="u", user_name="+85211111111",
                whatsapp_phone="+85211111111", ws_code="126610LN", status=OrderStatus.ACTIVE,
                country_code="HK", created_at=datetime(2026, 12, 1), updated_at=datetime(2026, 12, 1))
    base.update(kw)
    return Order(**base)


# --- _find_orders_for_rows --------------------------------------------------

async def _reference_find(ws_code, phone, text):
    """The per-row lookup as it was before batching."""
    from app.models.order import Order

    o = await Order.find_one(
        {"ws_code": ws_code, "whatsapp_phone": phone, "source_text": text}, sort=[("created_at", -1)])
    if o is None:
        o = await Order.find_one(
            {"ws_code": ws_code, "whatsapp_phone": phone, "status": "active"}, sort=[("updated_at", -1)])
    return str(o.id) if o else None


@pytest.mark.asyncio
async def test_find_orders_for_rows_matches_the_per_row_lookup(rdb):
    from app.models.order import Order, OrderStatus
    from app.services import pipeline

    await Order.insert_many([
        _order(source_text="a", created_at=datetime(2026, 12, 1)),
        _order(source_text="a", created_at=datetime(2026, 12, 3)),                      # newest with that text
        _order(source_text="b", status=OrderStatus.EXPIRED),
        _order(source_text="c", updated_at=datetime(2026, 12, 2)),
        _order(source_text="d", updated_at=datetime(2026, 12, 5)),                      # newest active, no text match
        _order(source_text="a", ws_code="5711/1A", reference="5711/1A"),
        _order(source_text="a", whatsapp_phone="+85222222222"),
    ])
    triples = [("126610LN", "+85211111111", t) for t in ("a", "b", "c", "zzz", "")] + [
        ("5711/1A", "+85211111111", "a"), ("5711/1A", "+85211111111", "nope"),
        ("126610LN", "+85222222222", "a"), ("126610LN", "+85233333333", "a"), ("UNKNOWN", "+85211111111", "a")]
    batched = await pipeline._find_orders_for_rows(triples)
    for t in triples:
        assert batched[t] == await _reference_find(*t), t
    assert await pipeline._find_order_for_row(*triples[0]) == batched[triples[0]]


# --- suggest_aliases --------------------------------------------------------

async def _reference_suggest(alias, ws_code, example):
    """suggest_alias as it was before batching."""
    import re

    from app.models.pipeline import AliasStatus, AliasSuggestion
    from app.models.watch import Watch

    alias = (alias or "").strip()
    if not alias or not ws_code or len(alias) > 80:
        return
    key = re.sub(r'\s+', ' ', alias.lower())
    watch = await Watch.find_one({"ws_code": ws_code})
    if watch and key in {a.strip().lower() for a in (watch.aliases or [])}:
        return
    existing = await AliasSuggestion.find_one({"alias_key": key, "ws_code": ws_code})
    if existing:
        if existing.status == AliasStatus.PENDING:
            existing.hits += 1
            if example and example not in existing.examples and len(existing.examples) < 5:
                existing.examples.append(example[:500])
            await existing.save()
        return
    await AliasSuggestion(alias=alias, alias_key=key, ws_code=ws_code,
                          examples=[example[:500]] if example else []).insert()


async def _alias_state():
    from app.models.pipeline import AliasSuggestion

    docs = await AliasSuggestion.find_all().to_list()
    return sorted((d.alias_key, d.ws_code, d.alias, d.status.value, d.hits, tuple(d.examples)) for d in docs)


async def _seed_aliases():
    from app.models.pipeline import AliasStatus, AliasSuggestion
    from app.models.watch import Watch

    await Watch(brand="Rolex", model="M", reference="126610LN", ws_code="126610LN", aliases=["Starbucks"],
                dealer_id="x", status="active").insert()
    await Watch(brand="Rolex", model="M2", reference="126334", ws_code="126334 Blue", dealer_id="x",
                status="active").insert()
    await AliasSuggestion(alias="Pepsi", alias_key="pepsi", ws_code="126610LN", examples=["old"]).insert()
    await AliasSuggestion(alias="Rejected", alias_key="rejected", ws_code="126610LN",
                          status=AliasStatus.REJECTED).insert()


SUGGESTIONS = [
    ("Pepsi", "126610LN", "text 1"),             # existing pending: hit + example
    ("pepsi ", "126610LN", "text 1"),            # same again: hit, example not repeated
    ("Starbucks", "126610LN", "x"),              # already an alias of the watch: nothing
    ("Rejected", "126610LN", "x"),               # rejected suggestion: nothing
    ("Blue  Jub", "126334 Blue", "first"),       # new
    ("blue jub", "126334 Blue", "second"),       # same new one again in the batch
    ("Blue Jub", "126334 Blue", "third"),
    (None, "126334 Blue", "x"), ("", "126334 Blue", "x"), ("x" * 81, "126334 Blue", "x"),
    ("Orphan", "NO SUCH WATCH", "e"), ("NoCode", None, "e"),
    ("Many", "126334 Blue", "e1"), ("Many", "126334 Blue", "e2"), ("Many", "126334 Blue", "e3"),
    ("Many", "126334 Blue", "e4"), ("Many", "126334 Blue", "e5"), ("Many", "126334 Blue", "e6"),
]


@pytest.mark.asyncio
async def test_suggest_aliases_equals_calling_suggest_alias_in_order(rdb):
    from app.services import pipeline

    await _seed_aliases()
    for s in SUGGESTIONS:
        await _reference_suggest(*s)
    expected = await _alias_state()

    from app.models.pipeline import AliasSuggestion

    await AliasSuggestion.find_all().delete()
    from app.models.pipeline import AliasStatus

    await AliasSuggestion(alias="Pepsi", alias_key="pepsi", ws_code="126610LN", examples=["old"]).insert()
    await AliasSuggestion(alias="Rejected", alias_key="rejected", ws_code="126610LN",
                          status=AliasStatus.REJECTED).insert()
    await pipeline.suggest_aliases(SUGGESTIONS)
    assert await _alias_state() == expected
    assert any(r[0] == "pepsi" and r[4] == 3 for r in expected)  # sanity: hits really counted


# --- _create_items: reposts -------------------------------------------------

def _row(text, phone="+85211111111", **meta):
    return {"Nummer": phone, "WS-Code": "126610LN", "_meta": {"source_text": text, "candidates": [], **meta}}


@pytest.mark.asyncio
async def test_create_items_reposts_refresh_the_newest_waiting_item_in_one_pass(rdb):
    from app.models.pipeline import PipelineItem, ReviewKind, ReviewStatus
    from app.services import pipeline
    from app.services.pipeline import text_key

    ctx = {"group_name": "G", "upload_id": "u2", "run_id": "r2"}

    def item(text, created, status=ReviewStatus.PENDING, group="G", occ=1, run="r1"):
        return PipelineItem(kind=ReviewKind.UNSURE, mode="WTS", group_name=group, upload_id="u1", run_id=run,
                            source_text=text, text_key=text_key(text), sender_phone="+85211111111",
                            status=status, occurrences=occ, created_at=created)

    older = item("wts 1", datetime(2026, 12, 1))
    newer = item("wts 1", datetime(2026, 12, 2))                      # the one a repost belongs to
    resolved = item("wts 2", datetime(2026, 12, 2), status=ReviewStatus.RESOLVED)
    other_group = item("wts 3", datetime(2026, 12, 2), group="Other")
    await PipelineItem.insert_many([older, newer, resolved, other_group])

    rows = [_row("wts 1"), _row("WTS  1"), _row("wts 1"),   # three reposts of one waiting item
            _row("wts 2"), _row("wts 2"),                    # only a resolved one exists: one new item, 2 occurrences
            _row("wts 3"),                                   # other group: new
            _row("wts 4")]                                   # unknown: new
    n = await pipeline._create_items(ReviewKind.UNSURE, rows, "WTS", ctx, {}, {})
    assert n == 7

    docs = await PipelineItem.find_all().to_list()
    by = {(d.source_text, d.group_name, d.created_at): d for d in docs}
    newer_d = by[("wts 1", "G", datetime(2026, 12, 2))]
    older_d = by[("wts 1", "G", datetime(2026, 12, 1))]
    assert newer_d.occurrences == 4 and newer_d.upload_id == "u2" and newer_d.run_id == "r2"
    assert newer_d.last_seen_at is not None
    assert older_d.occurrences == 1 and older_d.upload_id == "u1"
    fresh = [d for d in docs if d.created_at not in (datetime(2026, 12, 1), datetime(2026, 12, 2))]
    assert sorted((d.source_text, d.occurrences) for d in fresh) == [("wts 2", 2), ("wts 3", 1), ("wts 4", 1)]
    assert by[("wts 2", "G", datetime(2026, 12, 2))].occurrences == 1  # the resolved one is left alone


@pytest.mark.asyncio
async def test_create_items_ai_decisions_take_their_fields_per_row(rdb):
    from app.models.pipeline import PipelineItem, ReviewKind
    from app.services import pipeline

    rows = [_row("same text"), _row("same text")]  # AI decisions are never merged
    extras = [{"ai_ws_code": "A", "ai_reason": "ra", "order_id": "o1"},
              {"ai_ws_code": "B", "ai_reason": "rb", "order_id": None}]
    n = await pipeline._create_items(ReviewKind.AI_DECISION, rows, "WTS", {"run_id": "r"}, {}, {}, row_extras=extras)
    assert n == 2
    docs = await PipelineItem.find({"kind": "ai_decision"}).to_list()
    assert sorted((d.ai_ws_code, d.ai_reason, d.order_id) for d in docs) == [("A", "ra", "o1"), ("B", "rb", None)]


# --- price recheck with a shared pool ---------------------------------------

@pytest.mark.asyncio
async def test_recheck_held_with_cached_pools_matches_one_query_per_offer(rdb):
    from app.models.order import Order, OrderStatus
    from app.services import fx, price_flags

    rates = await fx.load_rates()

    async def seed():
        await Order.find_all().delete()
        docs = [_order(price=90000 + i * 500, usd_price=(90000 + i * 500) / 7.8, whatsapp_phone=f"+8521000000{i}",
                       user_name=f"+8521000000{i}", source_text=f"t{i}", created_at=datetime(2026, 12, 1) + timedelta(hours=i))
                for i in range(8)]
        await Order.insert_many(docs)
        return await Order.find_all().sort("+created_at").to_list()

    new_prices = [91000, 400000, 90500, 20000, 92000, 91500, 800000, 90000]  # some outliers, in a row

    async def run(use_pools):
        orders = await seed()
        pools = await price_flags.load_recheck_pools({"126610LN"}, rates) if use_pools else None
        out = []
        for o, p in zip(orders, new_prices):
            o.price, o.usd_price = p, p / 7.8
            await price_flags.recheck_held(o, rates, pools=pools)
            await o.save()  # stored before the next offer is rechecked, as the import does
            out.append((o.status, (o.price_flag or {}).get("cause")))
        return out

    assert await run(True) == await run(False)
    assert any(s == OrderStatus.HELD for s, _ in await run(False))  # the sequence does hold some


# --- check_new_orders siblings ----------------------------------------------

@pytest.mark.asyncio
async def test_check_new_orders_siblings_are_the_other_offers_of_the_same_message(rdb, monkeypatch):
    from app.services import price_flags

    msg = "126610LN 90k / 126334 70k"
    orders = [
        _order(source_text=msg, ws_code="126610LN", price=90000, usd_price=11500.0),
        _order(source_text=msg, ws_code="126334 Blue", price=70000, usd_price=9000.0),
        _order(source_text=msg, ws_code="126334 Blue", price=70000, usd_price=9000.0, whatsapp_phone="+85299999999"),
        _order(source_text="other", ws_code="126334 Blue", price=71000, usd_price=9100.0),
        _order(source_text=None, ws_code="126334 Blue", price=72000, usd_price=9200.0),
    ]
    seen = []

    def spy(l, pool, rates, siblings=()):
        seen.append((l.id, list(siblings)))
        return None

    monkeypatch.setattr(price_flags, "classify", spy)
    await price_flags.check_new_orders(orders, {"HKD": 7.8, "USD": 1.0})
    by_id = dict(seen)
    assert by_id["new:0"] == [("126334 Blue", 70000, "HKD")]
    assert by_id["new:1"] == [("126610LN", 90000, "HKD")]
    assert by_id["new:2"] == []   # same text, other phone
    assert by_id["new:3"] == [] and by_id["new:4"] == []


# --- route_rows: calls do not grow with the rows, timing is filled ---------

@pytest.mark.asyncio
async def test_route_rows_database_calls_do_not_scale_with_rows(rdb, monkeypatch):
    from mongomock.collection import Collection

    from app.api.v1.endpoints import whatsapp
    from app.models.order import Order
    from app.models.pipeline import PipelineItem
    from app.models.user import User
    from app.models.watch import Watch
    from app.services import ai_review, pipeline

    async def no_dispatch(ids, orders=None):
        return 0

    monkeypatch.setattr(whatsapp, "dispatch_new_listings_safe", no_dispatch)

    async def fake_review(items):
        return {i["id"]: ai_review.ReviewDecision(sure=True, ws_code=i["candidates"][0]["ws_code"], reason="r",
                                                  alias="nick") for i in items}

    monkeypatch.setattr(ai_review, "review_rows", fake_review)
    await Watch.insert_many([Watch(brand="Rolex", model=f"M{i}", reference=f"{1000 + i}", ws_code=f"{1000 + i} X",
                                   dealer_id="x", status="active") for i in range(30)])
    admin = User.model_construct(email="a@b.c", name="A", role="admin")
    admin.id = "000000000000000000000001"

    def matched(i):
        w = i % 30
        text = f"{1000 + w} X 2025 {90 + w}k HKD"
        return {"Nachrichten Art": "WTS", "Marke": "Rolex", "WS-Code": f"{1000 + w} X", "Monat/Jahr": "10/25",
                "Standort": "HK", "Zustand": "Unworn", "Bemerkungen": "", "Preis": f"{90000 + w * 1000} HKD",
                "Nummer": f"+8521000{i // 30:04d}", "Gruppe": "G", "Nachricht gepostet am": "01.01.30 10:00:00",
                "_meta": {"source_text": text, "message_text": text, "candidates": [{"ws_code": f"{1000 + w} X"}]}}

    calls = {"n": 0}
    names = ["find_one", "find_one_and_update", "update_one", "update_many", "insert_one", "insert_many",
             "bulk_write", "replace_one", "find"]
    for name in names:
        orig = getattr(Collection, name)

        def wrap(orig):
            def w(self, *a, **k):
                calls["n"] += 1
                return orig(self, *a, **k)
            return w

        monkeypatch.setattr(Collection, name, wrap(orig))

    async def run(n, run_id):
        calls["n"] = 0
        timing: dict = {}
        buckets = {"matched": [matched(i) for i in range(n)],
                   "needs_review": [dict(matched(i), **{"WS-Code": ""}) for i in range(n, n + n // 2)],
                   "discarded": [{"_meta": {"source_text": f"q{i}", "discard_reason": "q"}} for i in range(n)]}
        ctx = {"group_name": "G", "run_id": run_id, "upload_id": "u", "timing": timing}
        stats = await pipeline.route_rows(buckets, "WTS", ctx, {}, admin)
        return calls["n"], stats, timing

    small_calls, small, _ = await run(30, "r1")
    big_calls, big, timing = await run(240, "r2")   # reposts of 30 offers + 210 new
    assert big["imported"] + big["refreshed"] >= 240
    assert big_calls <= small_calls + 25, (small_calls, big_calls)   # 8x the rows, about the same calls
    assert big_calls < 120
    for k in ("route_WTS_prep", "route_WTS_ai", "route_WTS_import", "route_WTS_items",
              "route_WTS_import_load", "route_WTS_import_rows", "route_WTS_import_recompute"):
        assert k in timing and timing[k] >= 0, k
    assert await Order.find_all().count() > 0 and await PipelineItem.find_all().count() > 0
