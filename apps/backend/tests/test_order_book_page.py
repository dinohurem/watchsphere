"""/orders/book-page: one page of one side of a watch's order book, filtered and sorted on
the server the way the detail screens did it on the phone."""
from datetime import datetime, timedelta

import pytest
import pytest_asyncio


@pytest_asyncio.fixture
async def db(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.market_stats import WatchMarketStats
    from app.models.order import Order
    from app.models.user import User
    from app.models.watch import Watch, WatchStatus
    from app.services import fx

    client = AsyncMongoMockClient()
    await init_beanie(database=client["bookpage"], document_models=[Order, Watch, User, WatchMarketStats])

    async def rates(force=False):
        return {"USD": 1.0, "HKD": 7.8, "EUR": 0.9}

    monkeypatch.setattr(fx, "load_rates", rates)
    await Watch(brand="Rolex", model="Sub", reference="126610LN", ws_code="126610LN", dealer_id="d",
                status=WatchStatus.ACTIVE).insert()
    return client


async def _o(price, days_ago=1, *, status="active", side="sell", currency="USD", country="HK",
             year=None, month=None, year_raw=None):
    from app.models.order import Order, OrderStatus, OrderType

    o = Order(order_type=OrderType(side), brand="Rolex", model="Sub", reference="126610LN",
              ws_code="126610LN", price=price, currency=currency, usd_price=None, user_id="u",
              user_name="d", country_code=country, year=year, watch_month=month, year_raw=year_raw,
              status=OrderStatus(status), created_at=datetime.utcnow() - timedelta(days=days_ago))
    await o.insert()
    return o


async def _page(**kw):
    from app.api.v1.endpoints.orders import get_order_book_page

    args = dict(side="wts", range=None, sort="cheapest", locations=None, years=None, months=None,
                highlight=None, offset=0, limit=30, context=0)
    args.update(kw)
    return await get_order_book_page("126610LN", **args)


@pytest.mark.asyncio
async def test_pages_of_30_cover_every_row_once(db):
    for i in range(75):
        await _o(10_000 + i)
    seen = []
    offset = 0
    while True:
        page = await _page(offset=offset)
        assert page.total == 75
        assert len(page.items) <= 30
        seen += [e.price for e in page.items]
        if not page.has_more:
            break
        offset += len(page.items)
    assert seen == sorted(seen) and len(seen) == 75 and len(set(seen)) == 75
    # summary only on the first page
    assert (await _page()).summary is not None
    assert (await _page(offset=30)).summary is None


@pytest.mark.asyncio
async def test_cheapest_compares_currencies_and_puts_expired_and_unpriced_last(db):
    await _o(78_000, currency="HKD")        # 10,000 USD
    await _o(9_500, currency="USD")
    await _o(None)                            # no price
    await _o(5_000, 3, status="expired")      # cheapest, but expired
    page = await _page()
    assert [(e.price, e.expired) for e in page.items] == [
        (9_500, False), (78_000, False), (None, False), (5_000, True)]


@pytest.mark.asyncio
async def test_newest_and_period(db):
    await _o(1, 2)
    await _o(2, 1)
    await _o(3, 40)                           # active but outside 10D: hidden like on the phone
    page = await _page(sort="newest")
    assert [e.price for e in page.items] == [2, 1]
    assert page.side_total == 3
    page = await _page(sort="newest", range="ALL")
    assert [e.price for e in page.items] == [2, 1, 3]


@pytest.mark.asyncio
async def test_location_and_year_month_filters(db):
    await _o(1, country="DE", year=2022, month=3)
    await _o(2, country="FR", year_raw="2022+", year=2022)
    await _o(3, country="HK", year=2021, month=3)
    await _o(4, country="AE", year_raw="2019-2021", year=2019)
    assert [e.price for e in (await _page(locations="EU")).items] == [1, 2]
    assert [e.price for e in (await _page(locations="HK,AE")).items] == [3, 4]
    assert [e.price for e in (await _page(years="2022")).items] == [1, 2]
    assert [e.price for e in (await _page(months="3")).items] == [1, 3]
    assert [e.price for e in (await _page(years="2022", months="3")).items] == [1]
    assert (await _page(years="2019")).items == []


@pytest.mark.asyncio
async def test_highlight_extends_first_page_and_names_its_side(db):
    for i in range(50):
        await _o(1_000 + i)
    target = await _o(5_000, side="buy")
    far = await _o(9_000)                     # 51st sell row
    page = await _page(highlight=str(far.id))
    assert page.highlight_index == 50
    assert [e.id for e in page.items][-1] == str(far.id)
    assert page.highlight_side == "wts"
    page = await _page(highlight=str(target.id))
    assert page.highlight_side == "wtb" and page.highlight_index is None
    assert len(page.items) == 30


@pytest.mark.asyncio
async def test_highlight_far_down_the_list_is_still_on_the_first_page(db):
    for i in range(700):
        await _o(1_000 + i)
    far = await _o(99_000)                    # row 701 in cheapest order
    page = await _page(highlight=str(far.id))
    assert page.highlight_index == 700
    assert str(far.id) in [e.id for e in page.items]
    # the next page continues after it
    nxt = await _page(highlight=str(far.id), offset=len(page.items))
    assert nxt.items == [] and not page.has_more


@pytest.mark.asyncio
async def test_summary_counts_and_countries(db):
    await _o(10_000, country="HK")
    await _o(12_000, country="de")
    await _o(8_000, side="buy", country="AE")
    s = (await _page()).summary
    assert s["lowest_ask"] == 10_000 and s["highest_bid"] == 8_000
    assert s["wts_count_all_time"] == 2 and s["wtb_count_all_time"] == 1
    assert {c["code"] for c in s["countries"]} == {"HK", "DE", "AE"}


@pytest.mark.asyncio
async def test_bad_params_are_422(db):
    from fastapi import HTTPException

    for kw in ({"side": "x"}, {"sort": "x"}, {"range": "2W"}, {"years": "abc"}):
        with pytest.raises(HTTPException):
            await _page(**kw)


@pytest.mark.asyncio
async def test_highlight_window_starts_a_few_rows_above_the_marked_row(db):
    for i in range(300):
        await _o(1_000 + i)
    far = await _o(1_199.5)                   # row 200 in cheapest order
    page = await _page(highlight=str(far.id), context=3)
    assert page.offset == 197 and page.highlight_index == 200
    assert [e.id for e in page.items].index(str(far.id)) == 3
    assert len(page.items) == 33 and page.has_more and page.summary is not None
    # the rows above come with plain offset paging
    above = await _page(offset=167, limit=30)
    assert len(above.items) == 30 and above.items[-1].price == 1_196
