"""The reads of many offers are answered by an index alone and give what the old reads gave (Dec 2026)."""
from datetime import datetime

import pytest
from pymongo.errors import OperationFailure

from app.services import covered_reads
from tests.test_offer_lifecycle import _row, _run, odb  # noqa: F401  (fixture)
from tests.test_pipeline_route_batching import _order


def _index_fields(name):
    from app.models.order import Order

    return next(set(i.document["key"]) for i in Order.Settings.indexes
                if getattr(i, "document", {}).get("name") == name)


class _Spy:
    """Records what is asked of the orders collection through ``covered_reads.read``."""

    def __init__(self, monkeypatch):
        self.calls = []
        real = covered_reads.read

        async def read(col, query, projection, index):
            self.calls.append((query, projection, index))
            return await real(col, query, projection, index)

        monkeypatch.setattr(covered_reads, "read", read)


def _fields_of(query):
    return {f for f in query if not f.startswith("$")}


@pytest.mark.asyncio
async def test_every_field_a_covered_read_uses_is_in_its_index(odb, monkeypatch):  # noqa: F811
    """One field missing from the index and the database loads every offer again."""
    from app.services import market_stats, pipeline, price_flags
    from app.services import wtb_wts_service as generator

    spy = _Spy(monkeypatch)
    rates = {"USD": 1.0, "HKD": 7.8}
    await _run([_row()])
    await generator._load_app_peers(["126610LN"], rates)
    await price_flags.load_recheck_pools(["126610LN"], rates)
    await price_flags._siblings_by_text([("126610LN 105k hkd", "+85212345678")])
    await market_stats._load_listings(["126610LN"], rates)
    await pipeline._find_orders_for_rows([("126610LN", "+85212345678", "x")])
    await pipeline._refresh_reposts([{"sender": "+85212345678", "body": "126610LN 105k hkd",
                                      "ts": datetime(2026, 11, 21)}])
    assert len(spy.calls) >= 7
    assert {c[2] for c in spy.calls} == {covered_reads.BY_WATCH, covered_reads.BY_DEALER}
    for query, projection, index in spy.calls:
        missing = (_fields_of(query) | set(projection)) - _index_fields(index)
        assert not missing, (index, missing)
        assert None not in query.values()  # "is null" is not answered by an index


class _Collection:
    def __init__(self, error):
        self.error, self.hints = error, []

    def find(self, query, projection, hint=None):
        self.hints.append(hint)
        col = self

        class Cursor:
            async def to_list(self, _n):
                if hint and col.error:
                    raise col.error
                return [{"_id": 2}, {"_id": 1}]

        return Cursor()


@pytest.mark.asyncio
async def test_without_the_index_the_read_still_works_and_other_errors_are_raised():
    col = _Collection(OperationFailure("hint provided does not correspond to an existing index", 2))
    assert [d["_id"] for d in await covered_reads.read(col, {}, {}, "nope")] == [1, 2]
    assert col.hints == ["nope", None]

    col = _Collection(OperationFailure("operation exceeded time limit", 50))
    with pytest.raises(OperationFailure):
        await covered_reads.read(col, {}, {}, "x")
    assert col.hints == ["x"]  # not asked again without the index


@pytest.mark.asyncio
async def test_other_offers_of_a_message_are_the_same_dealers(odb):  # noqa: F811
    from app.models.order import Order
    from app.services import price_flags

    await Order.insert_many([
        _order(source_text="a", price=1), _order(source_text="a", price=2),
        _order(source_text="a", price=3, whatsapp_phone="+85222222222"),
        _order(source_text="b", price=4, whatsapp_phone="+85222222222"),
        _order(source_text="a", price=None), _order(source_text="c", price=5, whatsapp_phone=None)])
    got = await price_flags._siblings_by_text(
        [("a", "+85211111111"), ("b", "+85222222222"), ("c", None), ("", "+85211111111")])
    assert {k: sorted(p for _, p, _ in v) for k, v in got.items()} == {
        ("a", "+85211111111"): [1, 2], ("b", "+85222222222"): [4], ("c", None): [5]}


@pytest.mark.asyncio
async def test_a_superseded_offer_is_not_refreshed_by_a_repost(odb):  # noqa: F811
    from app.models.order import Order
    from app.services import pipeline
    from app.services.parser_rev import PARSER_REV

    common = dict(source_text="126610LN 90k hkd", parser_rev=PARSER_REV)
    kept, old = _order(**common), _order(**common, superseded_by="x")
    await Order.insert_many([kept, old])
    refreshed, _ = await pipeline._refresh_reposts(
        [{"sender": "+85211111111", "body": "126610LN 90k hkd", "ts": datetime(2026, 12, 9)}])
    assert refreshed == 1
    by = {o.superseded_by: o.created_at for o in await Order.find_all().to_list()}
    assert by == {None: datetime(2026, 12, 9), "x": datetime(2026, 12, 1)}


@pytest.mark.asyncio
async def test_repost_finds_an_active_offer_stored_without_a_phone(odb):  # noqa: F811
    from app.models.order import Order

    first = await _run([_row()])
    o = await Order.get(first["new_order_ids"][0])
    o.whatsapp_phone = None  # the dealer is only in the name
    await o.save()
    res = await _run([_row(posted="21.11.26 09:00:00")])
    assert res["new_order_ids"] == [] and res["refreshed_order_ids"] == [str(o.id)]


@pytest.mark.asyncio
async def test_photos_of_active_offers_only_are_kept(odb):  # noqa: F811
    from app.models.order import Order, OrderStatus
    from app.services import pipeline

    on, off = _order(), _order(status=OrderStatus.EXPIRED)
    link = _order(source_image="/images/" + "a" * 24)
    gone = _order(source_image="/images/" + "b" * 24, status=OrderStatus.EXPIRED)
    await Order.insert_many([on, off, link, gone])
    rows = {o.status.value: str(o.id) for o in await Order.find({"source_image": None}).to_list()}
    db = Order.get_motor_collection().database
    await db["pipeline_items"].insert_many([
        {"image_id": "p1", "order_id": rows["active"]}, {"image_id": "p2", "order_id": rows["expired"]},
        {"image_id": "p3", "order_id": None}, {"image_id": None, "order_id": rows["active"]},
        {"image_id": "", "order_id": rows["active"]}])
    assert await pipeline._active_order_images(db) == {"p1", "a" * 24}
