"""Duplicate live offers (Dec 2026 audit: 14,181 surplus active offers).

Causes checked here, each with a test that failed before the fix:
- the line key was exact text, so emoji / decoration changed the identity of a line;
- the offer identity used the INFERRED condition (Unworn vs Used) of the reading;
- a line that reached the app as a whole message and later as the offer's own line (#141) never matched;
- the daily collapse existed only as a manual endpoint.
"""
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from app.services import offer_dedupe
from app.services import offer_lifecycle as lifecycle
from tests.test_offer_lifecycle import _row, _run, odb  # noqa: F401  (fixture reuse)

T1 = "26.11.26 12:13:00"
T2 = "26.11.26 12:23:00"


async def _orders():
    from app.models.order import Order

    return await Order.find({}).to_list()


# --- line key ----------------------------------------------------------------

def test_line_key_ignores_emoji_decoration_and_punctuation():
    a = lifecycle.line_key("💛278384vi purple jub n11 $166k")
    b = lifecycle.line_key("🍬 278384vi  Purple JUB n11 $166k ")
    c = lifecycle.line_key("*278384vi* purple jub n11 - $166k!")
    assert a == b == c != ""


@pytest.mark.parametrize("other", [
    "278384vi purple jub n11 $167k",       # another price
    "278384vi purple jub n10 $166k",       # another card month
    "278384vi purple jub 2021 $166k",      # another year
    "278384vi green jub n11 $166k",        # another variant
    "278384vi purple oys n11 $166k",
])
def test_line_key_still_tells_pieces_apart(other):
    assert lifecycle.line_key(other) != lifecycle.line_key("278384vi purple jub n11 $166k")


def test_line_key_keeps_digit_grouping_apart():
    assert lifecycle.line_key("126610LN 1.5m") != lifecycle.line_key("126610LN 15m")


def test_own_line_key_finds_the_offers_line_in_a_whole_message():
    msg = "Hello\n126610LN 2022 hkd397k\n126610LN 2024 hkd422k\nthanks"
    assert lifecycle.own_line_key(msg, 397000, 2022) == lifecycle.line_key("126610LN 2022 hkd397k")
    assert lifecycle.own_line_key("126610LN 2024 hkd422k", 422000, 2024) == lifecycle.line_key("126610LN 2024 hkd422k")


def test_identity_condition_only_from_the_dealers_own_line():
    assert lifecycle.identity_condition("126610LN 105k hkd", "Used") == ""
    assert lifecycle.identity_condition("126610LN 105k hkd", "Unworn") == ""
    assert lifecycle.identity_condition("126610LN used 105k hkd", "Unworn") == "used"
    assert lifecycle.identity_condition("126610LN brand new 105k hkd", "Used") == "unworn"
    assert lifecycle.identity_condition("126610LN like new 105k hkd", "Unworn") == "used"
    assert lifecycle.identity_condition("126610LN unworn 105k", None) == "unworn"
    assert lifecycle.identity_condition("126610LN n11 105k", None) == ""
    # no text (hand-made CSV): the stated column is all there is
    assert lifecycle.identity_condition("", "Used") == "used"
    # a whole message: not one piece's line, keep the stored reading
    assert lifecycle.identity_condition("a\nb used\nc", "Unworn") == "unworn"


# --- import ------------------------------------------------------------------

@pytest.mark.asyncio
async def test_decorated_copy_of_a_line_in_another_group_is_one_offer(odb):
    a = _row(text="💛126610LN n11 105k hkd", cond="Unworn", posted=T1)
    b = _row(text="🍬 126610LN n11 105k hkd", cond="Used", posted=T1)
    a["Gruppe"], b["Gruppe"] = "Group A", "Group B"
    await _run([a, b])
    assert len(await _orders()) == 1
    await _run([_row(text="⭐126610LN  N11 105k hkd", cond="Used", posted="26.11.26 12:40:00")])
    assert len(await _orders()) == 1


@pytest.mark.asyncio
async def test_decorated_repost_with_new_price_updates_the_offer_and_its_history(odb):
    await _run([_row(text="💛126610LN n11 105k hkd", posted=T1)])
    await _run([_row(price="99.000 HKD", text="🍬126610LN n11 99k hkd", posted=T2)])
    (o,) = await _orders()
    assert o.price == 99000
    assert [h["price"] for h in o.price_history] == [105000]


@pytest.mark.asyncio
async def test_different_price_or_year_lines_stay_separate(odb):
    await _run([_row(text="126610LN n11 105k hkd", posted=T1)])
    await _run([_row(price="99.000 HKD", month_year="2021", text="126610LN 2021 99k hkd", posted=T1),
                _row(price="105.000 HKD", text="126610LN n11 105k hkd", posted=T1)])
    assert len(await _orders()) == 2


@pytest.mark.asyncio
async def test_own_line_matches_an_offer_stored_with_the_whole_message(odb):
    """#141 stores only the offer's own line for new imports; an offer imported before keeps the whole
    message as its source text. The same offer posted again must not become a second one."""
    msg = "Hi all\n126610LN n11 105k hkd\nthanks"
    await _run([_row(text=msg, posted=T1)])
    await _run([_row(text="126610LN n11 105k hkd", posted=T2)])
    assert len(await _orders()) == 1


# --- identity and the condition ----------------------------------------------

def _o(i, text, cond, price=105000, year=2026, month=11):
    return {"_id": i, "ws_code": "126610LN", "whatsapp_phone": "+85212345678", "order_type": "sell",
            "source_text": text, "year": year, "watch_month": month, "condition": cond, "price": price,
            "currency": "HKD", "created_at": datetime(2026, 11, 26, 12, 0) + timedelta(minutes=i),
            "last_seen_at": None}


def _ids(pairs):
    return [(old["_id"], keep["_id"]) for old, keep, _r in pairs]


def test_collapse_ignores_an_inferred_condition_and_decoration():
    pairs = offer_dedupe.plan([_o(1, "💛126610LN n11 105k hkd", "Unworn"), _o(2, "🍬 126610LN n11 105k hkd", "Used")])
    assert _ids(pairs) == [(1, 2)]


def test_collapse_exact_copy_with_different_text_and_inferred_condition():
    pairs = offer_dedupe.plan([_o(1, "126610LN n11 105k hkd", "Unworn"), _o(2, "126610LN n11 hkd 105k set", "Used")])
    assert _ids(pairs) == [(1, 2)]


def test_collapse_keeps_a_stated_new_and_a_stated_used_piece_apart():
    pairs = offer_dedupe.plan([_o(1, "126610LN used 105k hkd", "Used"), _o(2, "126610LN brand new 105k hkd", "Unworn")])
    assert pairs == []


def test_collapse_keeps_different_prices_and_years_apart():
    assert offer_dedupe.plan([_o(1, "126610LN n11 105k", "Unworn"), _o(2, "🍬126610LN n11 99k", "Unworn", price=99000)]) == []
    assert offer_dedupe.plan([_o(1, "126610LN n11 105k", "Unworn"),
                              _o(2, "126610LN 2021 105k", "Unworn", year=2021, month=None)]) == []


def test_collapse_matches_a_whole_message_text_with_the_own_line():
    msg = "Hi\n126610LN n11 105k hkd\n126610LN 2021 99k hkd"
    pairs = offer_dedupe.plan([_o(1, msg, "Unworn"), _o(2, "126610LN n11 105k hkd", "Unworn")])
    assert _ids(pairs) == [(1, 2)]


# --- the daily run -------------------------------------------------------------

@pytest_asyncio.fixture
async def cdb(odb):  # noqa: F811
    from beanie import init_beanie

    from app.models.pipeline import PipelineReportState

    await init_beanie(database=odb["offer_lifecycle_test"], document_models=[PipelineReportState])
    yield odb


async def _with_a_duplicate():
    """One imported offer and an older copy of it that reached the app with another decoration/condition."""
    from bson import ObjectId

    from app.models.order import Order

    await _run([_row(text="💛126610LN n11 105k hkd", cond="Unworn", posted=T2)])
    col = Order.get_motor_collection()
    doc = await col.find_one({})
    copy = dict(doc, _id=ObjectId(), source_text="🍬 126610LN n11 105k hkd", condition="Used",
                created_at=datetime(2026, 11, 26, 11, 0))
    await col.insert_one(copy)
    return doc["_id"], copy["_id"]


@pytest.mark.asyncio
async def test_scheduled_run_is_off_by_default(cdb):
    from app.core.config import settings

    assert settings.OFFER_COLLAPSE_MODE == "off"
    await _with_a_duplicate()
    assert await offer_dedupe.run_scheduled(datetime(2026, 12, 9, 5, 0)) is None
    assert {o.status.value for o in await _orders()} == {"active"}


@pytest.mark.asyncio
async def test_scheduled_dry_run_reports_and_changes_nothing(cdb, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "OFFER_COLLAPSE_MODE", "dry_run")
    await _with_a_duplicate()
    res = await offer_dedupe.run_scheduled(datetime(2026, 12, 9, 5, 0))
    assert res["dry_run"] and res["duplicates"] == 1 and res["scanned_active_offers"] == 2
    assert [o.status.value for o in await _orders()] == ["active", "active"]
    # once a day
    assert await offer_dedupe.run_scheduled(datetime(2026, 12, 9, 9, 0)) is None


@pytest.mark.asyncio
async def test_scheduled_apply_expires_the_older_copy_and_deletes_nothing(cdb, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "OFFER_COLLAPSE_MODE", "apply")
    kept, older = await _with_a_duplicate()
    assert await offer_dedupe.run_scheduled(datetime(2026, 12, 9, 3, 0)) is None  # before the hour
    res = await offer_dedupe.run_scheduled(datetime(2026, 12, 9, 5, 0))
    assert res["expired"] == 1
    by_id = {o.id: o for o in await _orders()}
    assert len(by_id) == 2
    assert by_id[older].status.value == "expired" and by_id[older].superseded_by == str(kept)
    assert by_id[kept].status.value == "active"
    # the next day finds nothing
    again = await offer_dedupe.run_scheduled(datetime(2026, 12, 10, 5, 0))
    assert again["duplicates"] == 0


@pytest.mark.asyncio
async def test_a_copy_that_lost_the_insert_race_refreshes_the_winner(odb):
    """The unique fingerprint itself needs a real MongoDB (tests/test_offer_duplicates_race_e2e.py); here the
    handler that runs when an insert collides."""
    from app.api.v1.endpoints import whatsapp
    from app.models.order import Order

    await _run([_row(text="💛126610LN n11 105k hkd", posted=T1)])
    (winner,) = await _orders()
    loser = winner.model_copy(update={"id": None, "price": 99000, "usd_price": None,
                                      "created_at": datetime(2026, 11, 26, 12, 30),
                                      "source_text": "🍬126610LN n11 99k hkd"})
    assert await whatsapp._refresh_from_copy(winner, loser, datetime.utcnow())
    (o,) = await Order.find({}).to_list()
    assert o.price == 99000 and [h["price"] for h in o.price_history] == [105000]
    # an older copy never overwrites a newer post
    older = winner.model_copy(update={"id": None, "price": 50000, "created_at": datetime(2026, 11, 20)})
    assert not await whatsapp._refresh_from_copy(o, older, datetime.utcnow())


def test_a_kept_offer_is_never_itself_superseded():
    """Rule 1 keeps the newest of a line; rule 2 may then find that kept offer is an exact copy of a newer
    one: everything points at the final survivor, no chain of superseded offers."""
    offers = [_o(1, "126610LN n11 105k hkd", "Unworn"), _o(2, "126610LN n11 105k hkd", "Unworn"),
              _o(3, "126610LN n11 hkd 105k set", "Unworn")]
    pairs = offer_dedupe.plan(offers)
    gone = {old["_id"] for old, _k, _r in pairs}
    assert gone == {1, 2} and all(keep["_id"] == 3 for _o_, keep, _r in pairs)
    assert not gone & {keep["_id"] for _o_, keep, _r in pairs}
