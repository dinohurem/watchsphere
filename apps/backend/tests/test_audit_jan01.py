"""Parser audit of 1 Jan 2027. 170 offers flagged YEAR_NOT_IN_LINE, all false: the audit did not see the month in
'new11', '/N11/' and ',N7/26', which only showed once the year changed. Two parser bugs: an arrival day next to a flag
('1/11🇭🇰') was read as the card date, and '90% Fullsticker' as '90% new'."""
import asyncio
import json
from datetime import datetime

import pytest

from app.services import parser_audit as pa
from app.services import wtb_wts_service as svc
from app.services.ws_quality.dates import read_date

HK = "+852 5555 0100"


def _w(ws_code, brand, reference, dial=""):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference, "dial": dial,
                       "bracelet": "", "aliases": [], "oem_references": [], "list_prices": {},
                       "status": "active", "cover_image": ""})


CATALOG = "\n".join([_w("126508", "Rolex", "126508"), _w("126610LN", "Rolex", "126610LN"),
                     _w("116610LN", "Rolex", "116610LN")])


@pytest.fixture(autouse=True)
def _no_ai(monkeypatch):
    async def none(*a, **k):
        return []
    monkeypatch.setattr(svc, "batch_ai_match", none)
    monkeypatch.setattr(svc, "batch_ai_verify", none)

    async def peers(ws_codes, rates):
        return {}
    monkeypatch.setattr(svc, "_load_app_peers", peers)


def _row(text):
    txt = f"[01.01.27, 05:00:00] {HK}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=1, ref_year=2027,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    rows = [r for v in out.values() for r in v]
    assert len(rows) == 1
    return rows[0].get("Monat/Jahr"), rows[0].get("Preis"), rows[0].get("Zustand")


# --- parser: the arrival day next to a flag ------------------------------------------------------- #

@pytest.mark.parametrize("text,expected", [
    ("Incoming stock 🇭🇰\n126508 yml w1 489k🪵\n1/11🇭🇰", ("01/27", "489,000 HKD", "")),
    ("🍑126508 w12 101k🪵  12/31🇭🇰", ("12/26", "101,000 HKD", "")),
    ("🍑126610ln n12 109k  1/11🇭🇰", ("12/26", "109,000 HKD", "Unworn")),
])
def test_an_arrival_day_next_to_a_flag_is_no_card_date(text, expected):
    assert _row(text) == expected


@pytest.mark.parametrize("text,year,month", [
    ("126610ln 11/24🇭🇰", 2024, 11),             # no other card month: the date can be the card's
    ("126610ln 11/24 full set 🇭🇰", 2024, 11),
    ("126610ln n11/24🇭🇰", 2024, 11),            # the N-month's own year
    ("126610ln w10/26 🇭🇰", 2026, 10),
    ("126610ln n12 2024 🇭🇰", 2024, 12),
    ("126610ln 11/2024🇭🇰", 2024, 11),
    ("126508 green w1/2027 🪵  1/12🇭🇰", 2027, 1),
])
def test_a_card_date_next_to_a_flag_stays(text, year, month):
    d = read_date(text, 1, 2027)
    assert (d.year, d.month) == (year, month)


# --- parser: a percentage of the stickers ---------------------------------------------------------- #

def test_ninety_percent_fullsticker_is_no_used_grade():
    assert _row("Submariner Date 116610LN / NEW / Fullset (90% Fullsticker) / 02/20 / 9.850€")[2] == "Unworn"


@pytest.mark.parametrize("text,expected", [
    ("116610LN new 90% full stickers", "Unworn"), ("116610LN 99%new full sticker", "Used"),
    ("116610LN 99% new with stickers", "Used"), ("116610LN 95% full set", "Used"),
])
def test_percent_grades(text, expected):
    assert svc.wts_condition(text, None, 2027) == expected


# --- audit ------------------------------------------------------------------------------------------ #

def offer(text, ws_code, **kw):
    return {"_id": "o1", "order_type": "sell", "ws_code": ws_code, "reference": ws_code, "whatsapp_phone": "+85255550100",
            "source_text": text, "price": None, "currency": "HKD", "year": None, "watch_month": None, "condition": None,
            "remarks": None, "created_at": datetime(2027, 1, 1, 5), **kw}


def codes(o):
    return [f["code"] for f in pa.audit_order(o)]


@pytest.mark.parametrize("text,ws_code,price,year,month", [
    ("67630bc new11 hkd950k", "67630BC", 950000, 2026, 11),
    ("15510st grey /N11/ 385K hkd", "15510ST", 385000, 2026, 11),
    ("5072R /N12/ 1.86m HKd", "5072R", 1860000, 2026, 12),
    ("126505 BIk N11//26 $454K🪵", "126505", 454000, 2026, 11),
    ("126301-0023 black,N7/26 $115000🏷", "126301", 115000, 2026, 7),
    ("Incoming stock 🇭🇰\n126508 yml w1 489k🪵\n1/11🇭🇰", "126508", 489000, 2027, 1),
    ("🫧RM032 Ultimate Edition n10 usdt145k\n🫧used 🫧\nRM 21-01rg ca 2021 like new usdt805K", "RM032 Ultimate",
     145000, 2026, 10),
])
def test_a_month_from_last_year_is_not_flagged(text, ws_code, price, year, month):
    cur = "USD" if "usdt" in text else "HKD"
    assert codes(offer(text, ws_code, price=price, year=year, watch_month=month, currency=cur)) == []


@pytest.mark.parametrize("text,year,month,expected", [
    ("67630bc new11 hkd950k", 2024, 11, ["YEAR_NOT_IN_LINE"]),
    ("67630bc new11 hkd950k", 2026, 10, ["MONTH_NOT_IN_LINE"]),
    ("67630bc black,N7/25 hkd950k", 2026, 7, ["YEAR_NOT_IN_LINE"]),
    ("67630bc blue hkd950k", 2026, None, ["YEAR_NOT_IN_LINE"]),
    ("67630bc new 11 pcs hkd950k", 2026, None, ["YEAR_NOT_IN_LINE"]),
])
def test_wrong_dates_stay_flagged(text, year, month, expected):
    assert codes(offer(text, "67630BC", price=950000, year=year, watch_month=month)) == expected


def test_a_case_size_is_no_watch_line():
    text = ("475,000$ USD 🇺🇸\nRichard Mille\nRM65-01 LeBron James Edition Split-Seconds Chronograph\n"
            "CASE/SIZE: CARBON 44.5 MM X50MM\n*Limited edition of 150 pieces*\nYEAR:DEC/2026 ✅")
    assert codes(offer(text, "RM65-01 Lebron James", price=475000, currency="USD", year=2026, watch_month=12)) == []


def test_a_country_code_is_no_watch_line():
    text = "Rolex GMT Master II\nRef. 116710LN\n• 2010\n• LC100\n• very good condition\n• Full Set\n10.350€ + 🏷"
    assert codes(offer(text, "116710LN", price=10350, currency="EUR", year=2010, condition="Used")) == []


def test_a_year_from_a_spaced_rm_line_is_still_a_neighbours():
    text = "RM 27-05 White 4.0m usdt\nRM 21-01 2020 full set 101000usdt"
    o = offer(text, "RM27-05 White", price=4000000, currency="USD", year=2020)
    assert codes(o) == ["YEAR_FROM_NEIGHBOR_LINE"]
