"""Parser audit of 2 Jan 2027. 39 offers flagged YEAR_NOT_IN_LINE, 38 false: a request takes its year from the header of
the message ('need new 2026+'), which the stored line does not hold; only visible once 2026 was last year. Behind it a
parser bug: a request header with a month and no year ('need N1') always meant 2026."""
import asyncio
import json
from datetime import datetime

import pytest

from app.services import parser_audit as pa
from app.services import wtb_wts_service as svc

HK = "+852 5555 0100"


def _w(ws_code, brand, reference):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference, "dial": "",
                       "bracelet": "", "aliases": [], "oem_references": [], "list_prices": {},
                       "status": "active", "cover_image": ""})


CATALOG = "\n".join([_w("5968R", "Patek Philippe", "5968R"), _w("126610LN", "Rolex", "126610LN")])


@pytest.fixture(autouse=True)
def _no_ai(monkeypatch):
    async def none(*a, **k):
        return []
    monkeypatch.setattr(svc, "batch_ai_match", none)
    monkeypatch.setattr(svc, "batch_ai_verify", none)

    async def peers(ws_codes, rates):
        return {}
    monkeypatch.setattr(svc, "_load_app_peers", peers)


def _request_dates(text, day, month, year):
    txt = f"[{day:02d}.{month:02d}.{year % 100:02d}, 05:00:00] {HK}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTB", ref_month=month, ref_year=year,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    return {r.get("WS-Code"): r.get("Monat/Jahr") for v in out.values() for r in v if r.get("WS-Code")}


# --- parser: the year of a month in a request header ---------------------------------------------- #

@pytest.mark.parametrize("header,day,month,year,expected", [
    ("Looking for N1 new full set", 2, 1, 2027, "01/27+"),
    ("Looking for N2 new full set", 10, 3, 2028, "02/28+"),
    ("Looking for N11 new full set", 10, 1, 2028, "11/27+"),
])
def test_a_header_month_takes_the_year_of_the_post(header, day, month, year, expected):
    dates = _request_dates(f"{header}\n5968R\n126610LN black", day, month, year)
    assert dates == {"5968R": expected, "126610LN": expected}


@pytest.mark.parametrize("header,day,month,year,expected", [
    ("Looking for N11 new full set", 2, 1, 2027, "11/26+"),
    ("Looking for N11 new full set", 20, 11, 2026, "11/26+"),
    ("Looking for 2026 new full set", 2, 1, 2027, "2026+"),
    ("Looking for N10/26 new full set", 2, 1, 2027, "10/26+"),
    ("Looking for 2026 N10 new full set", 2, 1, 2027, "10/26+"),
    ("Looking for new full set", 2, 1, 2027, ""),
])
def test_other_header_dates_stay(header, day, month, year, expected):
    dates = _request_dates(f"{header}\n5968R\n126610LN black", day, month, year)
    assert dates == {"5968R": expected, "126610LN": expected}


# --- audit ------------------------------------------------------------------------------------------ #

def offer(text, ws_code, **kw):
    return {"_id": "o1", "order_type": "sell", "ws_code": ws_code, "reference": ws_code, "whatsapp_phone": "+85255550100",
            "source_text": text, "price": None, "currency": "HKD", "year": None, "watch_month": None, "condition": None,
            "remarks": None, "created_at": datetime(2027, 1, 2, 5), **kw}


def codes(o):
    return [f["code"] for f in pa.audit_order(o)]


@pytest.mark.parametrize("text,ws_code,month,raw", [
    ("5968r,         5968g", "5968R", None, "2026+"),
    ("126610ln black", "126610LN", 11, "11/26+"),
    ("126610ln black", "126610LN", None, "2024-2026"),
])
def test_a_request_year_from_the_message_header_is_not_flagged(text, ws_code, month, raw):
    assert codes(offer(text, ws_code, order_type="buy", year=2026, watch_month=month, year_raw=raw)) == []


def test_a_request_year_its_line_contradicts_stays_flagged():
    o = offer("5968r 2024 full set", "5968R", order_type="buy", year=2026, year_raw="2026+")
    assert codes(o) == ["YEAR_NOT_IN_LINE"]


def test_an_offer_year_that_is_not_written_stays_flagged():
    assert codes(offer("5968r blue hkd950k", "5968R", price=950000, year=2026)) == ["YEAR_NOT_IN_LINE"]


@pytest.mark.parametrize("text,ws_code,price,currency,month", [
    ("👑RM 65-01Mclaren 邁凱倫N10/26 usdt385K", "RM65-01 McLaren", 385000, "USD", 10),   # glued to a Chinese word
    ("NEW 5810G N12/202y HKD2.55M", "5810G", 2550000, "HKD", 12),                        # a year missing a digit
])
def test_a_written_month_is_seen(text, ws_code, price, currency, month):
    good = offer(text, ws_code, price=price, currency=currency, year=2026, watch_month=month, condition="Unworn")
    assert codes(good) == []
    assert codes({**good, "watch_month": month - 1}) == ["MONTH_NOT_IN_LINE"]
    assert codes({**good, "year": 2023}) == ["YEAR_NOT_IN_LINE"]


@pytest.mark.parametrize("text,months", [
    ("5810G N6/84k N5", {5, 6}), ("5810G N8/26 2.5m", {8}), ("5810G N8/2026 2.5m", {8}), ("5072R /N12/ 1.86m", {12}),
])
def test_other_months_read_as_before(text, months):
    assert pa.written_months(text) == months


NEW_CALIBRE = "5711/1A nautilus blue dial - 2020 new calibre 330 - Fullset - -1 - 133.000€"


def test_a_new_calibre_is_no_new_watch():
    o = offer(NEW_CALIBRE, "5711/1A Blue", price=133000, currency="EUR", year=2020, condition="Used")
    assert codes(o) == []


def test_a_new_watch_stored_as_used_stays_flagged():
    o = offer("5711/1A blue 2020 new full set 133.000€", "5711/1A Blue", price=133000, currency="EUR", year=2020,
              condition="Used")
    assert codes(o) == ["CONDITION_CONTRADICTS_LINE"]
