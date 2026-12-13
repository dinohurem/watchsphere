"""Parser audit of 13 Dec 2026: findings the current parser still had, and an audit false alarm.

A bulleted or numbered reference is read, an unknown watch's price and year never go to the next known watch,
and an arrival date ("🛬11/12") is a day, not a year. Every line below is written by hand, none is a production
row."""
import asyncio
import json

import pytest

from app.services import parser_audit as pa
from app.services import wtb_wts_service as svc
from app.services.ws_quality.dates import read_date

HK = "+852 5555 0100"


def _w(ws_code, brand, reference):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference,
                       "dial": "", "bracelet": "", "aliases": [], "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("26331ST", "Audemars Piguet", "26331ST.OO.1220ST.01"),
    _w("15510ST", "Audemars Piguet", "15510ST.OO.1320ST.06"),
    _w("RM011", "Richard Mille", "RM011"),
    _w("126610LN", "Rolex", "126610LN"),
    _w("5212A", "Patek Philippe", "5212A"),
    _w("03.2040.4061/69.C496", "Zenith", "03.2040.4061/69.C496"),
])


@pytest.fixture(autouse=True)
def _no_ai(monkeypatch):
    async def none(*a, **k):
        return []
    monkeypatch.setattr(svc, "batch_ai_match", none)
    monkeypatch.setattr(svc, "batch_ai_verify", none)

    async def peers(ws_codes, rates):
        return {}
    monkeypatch.setattr(svc, "_load_app_peers", peers)


def _rows(text):
    txt = f"[08.12.26, 10:00:00] {HK}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    return [r for rows in out.values() for r in rows]


def _row(text, ws_code):
    rows = [r for r in _rows(text) if r.get("WS-Code") == ws_code]
    assert len(rows) == 1, rows
    return rows[0]


@pytest.fixture(scope="module")
def index():
    return asyncio.run(svc.build_watch_index(CATALOG))


# --- references behind a list bullet or a glued list number -------------------------------------------------

@pytest.mark.parametrize("line,ref", [
    ("-03.2040.4061/69.C496", "03.2040.4061/69.C496"),
    ("--5212A white", "5212A"),
    ("10.15510ST.OO.1320ST.06", "15510ST.OO.1320ST.06"),
    ("3.126610LN", "126610LN"),
])
def test_bulleted_and_numbered_references_are_read(index, line, ref):
    assert svc.find_references(line, index) == [ref]


@pytest.mark.parametrize("line", ["N12-5212A", "2026-5212A", "price 10.26331ST"])
def test_a_glued_number_that_is_no_list_number_still_hides_the_token(index, line):
    assert svc.find_references(line, index) == []


def test_a_bulleted_watch_in_a_list_gets_its_own_row():
    text = ("-RM011 NTPT $1.5M 2021 (No buckle)\n--OTHER BRAND\n-1234-567 $132000 9/2026\n--ZENITH\n"
            "-03.2040.4061/69.C496\n$180000 -25 10/2026")
    row = _row(text, "03.2040.4061/69.C496")
    assert (row["Monat/Jahr"], row["Preis"]) == ("10/26", "135,000 HKD")
    assert _row(text, "RM011")["Monat/Jahr"] == "2021"


def test_a_numbered_reference_takes_its_own_block_not_the_one_above():
    text = ("8. Code 26331ST.OO.1220ST.01\nWhite Gold\nFull set unworn, card dated Aug 2021\nPrice:88,000 USDT\n"
            "10.15510ST.OO.1320ST.06\nSteel Royal Oak\nSome words about the watch.")
    assert _row(text, "26331ST")["Preis"] == "88,000 USD"
    assert all(r.get("Preis") != "88,000 USD" for r in _rows(text) if r.get("WS-Code") == "15510ST")


# --- an unknown watch's price and year stay with it -----------------------------------------------------------

def test_numbered_table_row_of_an_unknown_watch_keeps_its_price_and_year():
    text = "3\t999999 Green Oys\nUSED 2010\nHKD 50,000\n4\t126610LN Black\nNEW N10/21\nHKD 115,000"
    row = _row(text, "126610LN")
    assert (row["Monat/Jahr"], row["Preis"]) == ("10/21", "115,000 HKD")


def test_a_named_watch_below_does_not_give_its_year():
    text = "🐲RM011 black New HKD:2000000\n🧶Some Maker Grand Sport Split Seconds 2019 like new USDT:200000"
    row = _row(text, "RM011")
    assert (row["Monat/Jahr"], row["Preis"]) == ("", "2,000,000 HKD")


def test_the_lines_below_a_watch_without_own_price_still_count():
    row = _row("126610LN black\nUsed 2021 full set\nhkd 108000", "126610LN")
    assert (row["Monat/Jahr"], row["Preis"]) == ("2021", "108,000 HKD")


# --- arrival dates --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["126610LN $90K 🛬11/12", "126610LN $90K ✈️ 3/1", "126610LN arrive 11/12 hkd 90k",
                                  "126610LN eta 20.12 hkd 90k"])
def test_an_arrival_date_is_no_card_date(text):
    assert read_date(text, 12, 2026).year is None
    assert pa.written_years(text) == set()


@pytest.mark.parametrize("text,year", [("126610LN 11/12 hkd 90k", 2012), ("126610LN W11 arrival 2025", 2025)])
def test_other_dates_still_read(text, year):
    assert read_date(text, 12, 2026).year == year
    assert year in pa.written_years(text)


def test_arrival_date_on_the_price_line_does_not_set_the_year():
    row = _row("🏀126610LN Black\n$90K 🪛🛬11/12", "126610LN")
    assert row["Monat/Jahr"] in ("", "12/26")
