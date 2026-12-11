"""An unchanged repost of a line must not store another extracted listing every hour."""
from datetime import datetime, timedelta

import pytest

from tests.test_offer_lifecycle import _row, _run, odb  # noqa: F401  (odb is a fixture)


async def _listings():
    from app.models.whatsapp_import import ExtractedWatchListing

    return await ExtractedWatchListing.find_all().to_list()


def _at(base: datetime, hours: float) -> str:
    return (base + timedelta(hours=hours)).strftime("%d.%m.%y %H:%M:%S")


BASE = datetime.utcnow().replace(microsecond=0) - timedelta(days=9)


@pytest.mark.asyncio
async def test_first_post_stores_one_listing(odb):
    await _run([_row(posted=_at(BASE, 0))])
    assert len(await _listings()) == 1


@pytest.mark.asyncio
async def test_hourly_repost_of_unchanged_line_stores_no_new_listing(odb):
    for h in range(0, 5):
        await _run([_row(posted=_at(BASE, h))])
    assert len(await _listings()) == 1


@pytest.mark.asyncio
async def test_price_change_stores_a_new_listing(odb):
    await _run([_row(posted=_at(BASE, 0))])
    await _run([_row(posted=_at(BASE, 1), price="110.000 HKD")], guard=False)
    assert len(await _listings()) == 2


@pytest.mark.asyncio
async def test_repost_after_refresh_window_stores_a_fresh_listing(odb):
    await _run([_row(posted=_at(BASE, 0))])
    await _run([_row(posted=_at(BASE, 24 * 4))])  # stored listing is 4 days old: refresh it
    assert len(await _listings()) == 2
    await _run([_row(posted=_at(BASE, 24 * 4 + 1))])  # the new one is 1 hour old
    assert len(await _listings()) == 2


@pytest.mark.asyncio
async def test_same_line_in_two_groups_of_one_import_stores_one_listing(odb):
    await _run([_row(posted=_at(BASE, 0)), dict(_row(posted=_at(BASE, 0)), Gruppe="Other group")])
    assert len(await _listings()) == 1


def test_only_import_id_is_indexed():
    from app.models.whatsapp_import import ExtractedWatchListing

    assert ExtractedWatchListing.Settings.indexes == ["import_id"]


@pytest.mark.asyncio
async def test_hourly_reposter_gets_a_fresh_listing_at_least_every_three_days(odb):
    from app.models.whatsapp_import import ExtractedWatchListing

    for h in range(0, 24 * 7 + 1):  # a week of hourly reposts
        await _run([_row(posted=_at(BASE, h))])
    stamps = sorted(l.message_timestamp for l in await ExtractedWatchListing.find_all().to_list())
    assert 3 <= len(stamps) <= 4  # not one per hour
    assert stamps[0] == BASE
    assert all(b - a <= timedelta(days=3, hours=1) for a, b in zip(stamps, stamps[1:]))
    assert BASE + timedelta(days=7) - stamps[-1] <= timedelta(days=3, hours=1)
