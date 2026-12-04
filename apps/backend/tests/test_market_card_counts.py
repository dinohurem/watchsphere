"""Card counts come from live orders, so the card and the watch page always show the same number."""
import asyncio

from app.services import market_cards, market_stats


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_stats_for_uses_live_counts_over_stored_stats(monkeypatch):
    async def stored(codes):
        return {"WS1": {"wts_count": 713, "wtb_count": 9, "change_1m_pct": 2.5, "retail_pct": 10.0}}

    async def live(codes):
        return {"WS1": {"wts_count": 642, "wtb_count": 4}}

    monkeypatch.setattr(market_stats, "card_stats", stored)
    monkeypatch.setattr(market_cards, "_live_counts", live)
    out = _run(market_cards.stats_for(["WS1", "WS2"]))
    assert out["WS1"]["wts_count"] == 642 and out["WS1"]["wtb_count"] == 4
    assert out["WS1"]["change_1m_pct"] == 2.5  # the rest of the stored stats is kept
    assert out["WS2"]["wts_count"] == 0  # no live orders at all


def test_stats_for_keeps_stored_counts_when_live_query_fails(monkeypatch):
    async def stored(codes):
        return {"WS1": {"wts_count": 713, "wtb_count": 9}}

    async def broken(codes):
        return None

    monkeypatch.setattr(market_stats, "card_stats", stored)
    monkeypatch.setattr(market_cards, "_live_counts", broken)
    assert _run(market_cards.stats_for(["WS1"]))["WS1"]["wts_count"] == 713


def test_live_counts_are_cached_and_only_new_codes_are_queried(monkeypatch):
    calls = []

    async def live(codes):
        calls.append(sorted(codes))
        return {c: {"wts_count": 5} for c in codes if c != "EMPTY"}

    monkeypatch.setattr(market_cards, "_live_counts", live)

    async def run():
        first = await market_cards._cached_live_counts(["A", "EMPTY"])
        second = await market_cards._cached_live_counts(["A", "EMPTY", "B"])
        return first, second

    first, second = _run(run())
    assert first == {"A": {"wts_count": 5}}
    assert second == {"A": {"wts_count": 5}, "B": {"wts_count": 5}}
    assert calls == [["A", "EMPTY"], ["B"]]  # A and EMPTY (no orders) came from the cache


def test_expired_counts_are_served_stale_and_recounted_in_the_background(monkeypatch):
    counts = {"A": 5}
    calls = []

    async def live(codes):
        calls.append(list(codes))
        return {"A": {"wts_count": counts["A"]}}

    monkeypatch.setattr(market_cards, "_live_counts", live)
    monkeypatch.setattr(market_cards, "COUNT_TTL_SECONDS", 0)

    async def run():
        await market_cards._cached_live_counts(["A"])
        counts["A"] = 6
        stale = await market_cards._cached_live_counts(["A"])  # answers at once with the old count
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        fresh = await market_cards._cached_live_counts(["A"])
        return stale, fresh

    stale, fresh = _run(run())
    assert stale == {"A": {"wts_count": 5}}
    assert fresh == {"A": {"wts_count": 6}}
    assert len(calls) >= 2


def test_failed_live_count_is_not_cached(monkeypatch):
    state = {"fail": True}

    async def live(codes):
        return None if state["fail"] else {"A": {"wts_count": 3}}

    monkeypatch.setattr(market_cards, "_live_counts", live)

    async def run():
        failed = await market_cards._cached_live_counts(["A"])
        state["fail"] = False
        return failed, await market_cards._cached_live_counts(["A"])

    assert _run(run()) == (None, {"A": {"wts_count": 3}})


def test_brand_tabs_are_cached_and_refreshed_in_the_background(monkeypatch):
    from app.api.v1.endpoints import market_browse

    order = [["Rolex", "Patek Philippe"]]
    calls = []

    async def compute():
        calls.append(1)
        return list(order[0])

    monkeypatch.setattr(market_browse, "_compute_brand_tabs", compute)

    async def run():
        first = await market_browse.brand_tabs(current_user=None)
        cached = await market_browse.brand_tabs(current_user=None)
        assert len(calls) == 1
        monkeypatch.setattr(market_browse, "BRAND_TABS_TTL_SECONDS", 0)
        market_browse.clear_brand_tabs_cache()
        await market_browse.brand_tabs(current_user=None)  # cached again, already expired
        order[0] = ["Patek Philippe", "Rolex"]
        stale = await market_browse.brand_tabs(current_user=None)  # old order, refresh started
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return first, cached, stale, market_browse._brand_tabs_cache[1]

    first, cached, stale, refreshed = _run(run())
    assert first == cached == stale == ["Rolex", "Patek Philippe"]
    assert refreshed == ["Patek Philippe", "Rolex"]


def test_signal_ranking_is_cached_and_refreshed_in_the_background(monkeypatch):
    from app.api.v1.endpoints import market_browse

    ranking = [["A", "B"]]
    calls = []

    async def compute():
        calls.append(1)
        return list(ranking[0])

    async def run():
        first = await market_browse._cached_ranking(("all", "top_movers", "most"), compute)
        again = await market_browse._cached_ranking(("all", "top_movers", "most"), compute)
        assert len(calls) == 1
        monkeypatch.setattr(market_browse, "RANKING_TTL_SECONDS", 0)
        market_browse.clear_ranking_cache()
        await market_browse._cached_ranking(("all", "top_movers", "most"), compute)
        ranking[0] = ["B", "A"]
        stale = await market_browse._cached_ranking(("all", "top_movers", "most"), compute)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return first, again, stale, market_browse._ranking_cache[("all", "top_movers", "most")][1]

    first, again, stale, refreshed = _run(run())
    assert first == again == stale == ["A", "B"]
    assert refreshed == ["B", "A"]


def test_empty_ranking_is_not_cached(monkeypatch):
    from app.api.v1.endpoints import market_browse

    results = [[], ["A"]]

    async def compute():
        return results.pop(0)

    async def run():
        return (await market_browse._cached_ranking(("k",), compute),
                await market_browse._cached_ranking(("k",), compute))

    assert _run(run()) == ([], ["A"])
