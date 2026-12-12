"""Parser audit of 12 Dec 2026: most findings were offers read BEFORE the fixes of #156 (a neighbour's year,
a condition from another line, a labelled card date) that dealers keep reposting. The repost check only
compares price and year with the whole message, so a year written anywhere in the list, a wrong month or a
wrong condition kept the old reading alive and pulled it into every day's audit. Offers now carry the
parser revision that read them; a repost of a line read by an older revision is read again once.
Lines are written by hand after the audit's examples (numbers changed), none is a production row."""
from datetime import datetime, timedelta

import pytest

from app.services import parser_audit as pa
from app.services import parser_rev
from tests.test_repost_overwrite import _repost, _stored, pdb  # noqa: F401  (fixture reuse)
from tests.test_offer_lifecycle import odb  # noqa: F401

NOW = datetime(2026, 12, 12, 7, 0)


def offer(text, ws, **kw):
    base = {"_id": "o1", "order_type": "sell", "ws_code": ws, "reference": ws, "whatsapp_phone": "+85212345678",
            "source_text": text, "price": None, "currency": "HKD", "year": None, "watch_month": None,
            "condition": "Unworn", "remarks": None, "created_at": NOW - timedelta(hours=2),
            "parser_rev": parser_rev.PARSER_REV}
    base.update(kw)
    return base


def codes(o):
    return [f["code"] for f in pa.audit_order(o)]


# --- audit: a two-digit year glued to the N-month -------------------------------------------------------

def test_two_digit_year_before_the_n_month_is_a_written_year():
    text = "⭐ NEW AP 15416cd Blue Ceramic 25n11 3.10M HKD"
    assert codes(offer(text, "15416CD", price=3_100_000, year=2025, watch_month=11)) == []
    # a wrong year or month against it is still flagged
    assert codes(offer(text, "15416CD", price=3_100_000, year=2026, watch_month=11)) == ["YEAR_NOT_IN_LINE"]
    assert codes(offer(text, "15416CD", price=3_100_000, year=2025, watch_month=3)) == ["MONTH_NOT_IN_LINE"]


def test_a_reference_is_not_a_year_and_month():
    assert pa.written_years("W2SA0016 N3") == set()
    assert pa.written_years("126500LN 24n3") == {2024}


# --- audit: "like new ... New" -----------------------------------------------------------------------------

def test_like_new_with_a_bare_new_is_not_a_contradiction():
    text = "❄ 26574OR.OO.D030CA.01 - 2018, like new - New $760k"
    assert codes(offer(text, "26574OR", price=760_000, year=2018, condition="Used")) == []


def test_a_plain_new_still_contradicts_a_stored_used():
    assert codes(offer("126500LN/ 2026new/ 1.21m", "126500LN", price=1_210_000, year=2026,
                       condition="Used")) == ["CONDITION_CONTRADICTS_LINE"]


# --- audit: findings on offers read by an older parser are marked ------------------------------------------

def test_findings_on_an_old_reading_are_marked_stale():
    o = offer("126500LN/ 2026new/ 1.21m", "126500LN", price=1_210_000, year=2026, condition="Used",
              parser_rev="0ld0ld0ld0ld")
    (f,) = pa.audit_order(o)
    assert f["stale"] is True
    (f,) = pa.audit_order(dict(o, parser_rev=parser_rev.PARSER_REV))
    assert f["stale"] is False


def test_email_says_how_many_findings_are_old_readings():
    old = pa._finding("YEAR_NOT_IN_LINE", offer("x", "116500LN", parser_rev=None), "offer year 2026", "x")
    new = pa._finding("YEAR_NOT_IN_LINE", offer("y", "116500LN"), "offer year 2026", "y")
    counts, examples = pa.summarise([old, new])
    result = {"checked": 2, "hours": 24, "total_findings": 2, "counts": counts, "examples": examples,
              "stale_counts": pa.summarise([old], 0)[0]}
    lines = pa.email_lines(result)
    assert any("1 of the 2 are on offers read by an older parser" in ln for ln in lines)
    assert "YEAR_NOT_IN_LINE: 2 (1 old parser)" in lines
    assert sum(ln.startswith("    ") and ln.endswith("[old parser]") for ln in lines) == 1


# --- parser revision --------------------------------------------------------------------------------------

def test_revision_follows_the_parser_source(tmp_path):
    (tmp_path / "ws_quality").mkdir()
    (tmp_path / "wtb_wts_service.py").write_text("A = 1\n")
    (tmp_path / "ws_quality" / "dates.py").write_text("B = 1\n")
    (tmp_path / "pipeline.py").write_text("C = 1\n")
    rev = parser_rev.compute(tmp_path)
    assert len(rev) == 12 and rev == parser_rev.compute(tmp_path)
    (tmp_path / "pipeline.py").write_text("C = 2\n")  # not a parser file
    assert parser_rev.compute(tmp_path) == rev
    (tmp_path / "ws_quality" / "dates.py").write_text("B = 2\n")
    assert parser_rev.compute(tmp_path) != rev


def test_no_parser_sources_gives_a_fixed_revision(tmp_path):
    assert parser_rev.compute(tmp_path) == "unknown"


# --- a repost of a line read by an older parser is read again, once -------------------------------------

@pytest.mark.asyncio
async def test_old_reading_whose_year_is_written_elsewhere_in_the_list_is_read_again(pdb):  # noqa: F811
    from app.models.order import Order
    from app.services import pipeline

    # stored 2026 (the next line's "2026-11"), its own line says 2020: the price/year check passes on the
    # whole message, the revision does not
    text = "🫐New card 126610LN Mercedes hand 2020 HKD:100000\n3⃣New 126710BLRO 2026-11 HKD:150000"
    o = await _stored(100_000, 2026, text, None, parser_rev=None)
    n, again = await pipeline._refresh_reposts([_repost(text)])
    assert n == 0 and len(again) == 1
    assert (await Order.get(o.id)).parser_rev == parser_rev.PARSER_REV
    # a reading the generator did not import again (held, review) is not re-read on every repost
    n, again = await pipeline._refresh_reposts([_repost(text, ts=datetime(2026, 11, 26, 13, 0))])
    assert again == [] and n == 1


@pytest.mark.asyncio
async def test_current_reading_is_refreshed_not_read_again(pdb):  # noqa: F811
    from app.services import pipeline

    await _stored(2_018_000, 2022, "126610LN 22y hkd2.018M", None)
    n, again = await pipeline._refresh_reposts([_repost("126610LN 22y hkd2.018M")])
    assert n == 1 and again == []


@pytest.mark.asyncio
async def test_switch_off_keeps_the_old_behaviour(pdb, monkeypatch):  # noqa: F811
    from app.core.config import settings
    from app.models.order import Order
    from app.services import pipeline

    monkeypatch.setattr(settings, "REPOST_REREAD_ON_PARSER_CHANGE", False)
    o = await _stored(2_018_000, 2022, "126610LN 22y hkd2.018M", None, parser_rev=None)
    n, again = await pipeline._refresh_reposts([_repost("126610LN 22y hkd2.018M")])
    assert n == 1 and again == []
    assert (await Order.get(o.id)).parser_rev is None
