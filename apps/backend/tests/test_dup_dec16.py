"""Duplicate live offers of Dec 16: the dealer reposts the same offer in other words (another spelling of the
price, a nickname of the dial). Every line below is written by hand, none is a production row."""
import pytest

from tests.test_duplicate_offers import _orders
from tests.test_offer_lifecycle import _row, _run, odb  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize("first,second", [
    ("💛126610LN black W12 $137K", "💕126610ln black W12 $137000"),
    ("💕126610LN N12 $137k", "💞 126610LN black N12 $137k"),
])
async def test_a_reworded_repost_with_the_same_reading_is_one_offer(odb, first, second):
    await _run([_row(text=first, price="137.000 HKD", month_year="12/26", posted="26.11.26 12:13:00")])
    await _run([_row(text=second, price="137.000 HKD", month_year="12/26", posted="27.11.26 12:13:00")])
    assert len(await _orders()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("first,second", [
    ("💛126610LN black W12 $137K", "💕126610ln black W12 $137000"),
    ("💕126610LN N12 $137k", "💞 126610LN black W12 $137k"),
])
async def test_a_reworded_copy_in_another_group_of_the_same_import_is_one_offer(odb, first, second):
    a = _row(text=first, price="137.000 HKD", month_year="12/26", posted="26.11.26 12:13:00")
    b = _row(text=second, price="137.000 HKD", month_year="12/26", posted="26.11.26 12:20:00")
    a["Gruppe"], b["Gruppe"] = "Group A", "Group B"
    await _run([a, b])
    assert len(await _orders()) == 1


@pytest.mark.asyncio
async def test_a_reworded_repost_next_to_other_pieces_of_the_watch_is_one_offer(odb):
    await _run([_row(text="126610LN N10 N11 160k 4pcs", price="160.000 HKD", month_year="10/26", posted="26.11.26 12:13:00"),
                _row(text="126610LN 2024 150k", price="150.000 HKD", month_year="2024", posted="26.11.26 12:13:00")])
    await _run([_row(text="💕126610LN n10 $160k", price="160.000 HKD", month_year="10/26", posted="27.11.26 12:13:00")])
    assert len(await _orders()) == 2
