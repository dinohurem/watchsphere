"""Random sample of 12 Dec 2026 (198 offers against their source lines): "Looking to sell" read as a buy request,
a discount written before the list price not applied, "date of today (dd/mm/yyyy)" not read from the text, and an
audit false alarm on a "2026.10y" date line. Every line below is written by hand, none is a production row."""
import asyncio
import json

import pytest

from app.services import parser_audit as pa
from app.services import wtb_wts_service as svc
from app.services.ws_quality.dates import read_date

HK = "+852 5555 0100"


def _w(ws_code, brand, reference, model="", list_prices=None):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": model, "reference": reference,
                       "dial": "", "bracelet": "", "aliases": [], "oem_references": [],
                       "list_prices": list_prices or {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("5208R", "Patek Philippe", "5208R", "Grand Complications"),
    _w("5212A", "Patek Philippe", "5212A", "Complications"),
    _w("WSSA0030", "Cartier", "WSSA0030", "Santos", {"HK": 60000}),
    _w("WSSA0018", "Cartier", "WSSA0018", "Santos", {"HK": 70600}),
    _w("WGPN0050", "Cartier", "WGPN0050", "Panthère"),
    _w("124060", "Rolex", "124060", "Submariner"),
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


def _gen(text, mode="WTS"):
    txt = "".join(f"[08.12.26, 10:00:{i:02d}] {HK}: {m}\n" for i, m in enumerate(text.split("\n---\n")))
    out = asyncio.run(svc.process_generation(txt_content=txt, mode=mode, ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    return [r for rows in out.values() for r in rows]


def _row(text, ws_code, mode="WTS"):
    rows = [r for r in _gen(text, mode) if r.get("WS-Code") == ws_code]
    assert len(rows) == 1, rows
    return rows[0]


# --- 1. "Looking to sell" is a sale ------------------------------------------------------------------------

@pytest.mark.parametrize("head", ["Looking to sell", "looking to offload", "Looking to let go"])
def test_looking_to_sell_is_an_offer_not_a_request(head):
    text = f"{head}\n5208R naked 300k USD!!!\ncan ship monday"
    assert _row(text, "5208R")["Preis"] == "300,000 USD"
    assert [r for r in _gen(text, "WTB") if r.get("WS-Code") == "5208R"] == []


def test_looking_for_is_still_a_request():
    assert _row("Looking for 5212A white\nnew 2026", "5212A", "WTB")
    assert [r for r in _gen("Looking for 5212A white\nnew 2026") if r.get("WS-Code") == "5212A"] == []


# --- 2. a discount written before the list price: applied only when the number IS the catalogue list price --

def test_discount_before_the_price_is_applied_when_the_number_is_the_list_price():
    row = _row("WSSA0030, -15%, N10 - HKD 60,000", "WSSA0030")
    assert row["Preis"] == "51,000 HKD"


def test_discount_before_the_price_is_kept_when_the_number_already_is_net():
    # catalogue HK list 70,600; 70,600 - 15 % = 60,010: the 60,000 written is the dealer's net price
    assert _row("WSSA0018, -15%, N10 - HKD 60,000", "WSSA0018")["Preis"] == "60,000 HKD"


def test_discount_on_the_line_above_the_list_price():
    assert _row("WSSA0030 N11\n-20%\nHKD 60,000", "WSSA0030")["Preis"] == "48,000 HKD"


def test_discount_before_the_price_without_a_catalogue_list_price_stays_a_remark():
    # owner rule: "-20% $87,200" - the price written after the discount is already net
    row = _row("WGPN0050 N11 -20% HKD 90,000", "WGPN0050")
    assert row["Preis"] == "90,000 HKD"
    assert "-20% Retail" in row["Bemerkungen"]


@pytest.mark.parametrize("line,price", [
    ("WGPN0050 N11 HKD 90,000", "90,000"),           # no discount at all
    ("WGPN0050 99% new HKD 90,000", "90,000"),       # a condition grade, no minus
    ("WGPN0050 N11 $90000 -20%", "72,000"),          # the usual order, unchanged
])
def test_price_info_other_forms_are_unchanged(line, price):
    assert svc.price_info(line, "HK")["price"] == price


# --- 3. "date of today (dd/mm/yyyy)" is the card date ---------------------------------------------------

@pytest.mark.parametrize("text,month", [
    ("Rolex Submariner 124060, date of today (05/12/2026), full set", 12),
    ("124060 dated 03/11/2026 full set", 11),
])
def test_labelled_full_dates(text, month):
    d = read_date(text, 12, 2026)
    assert (d.year, d.month) == (2026, month)


def test_unlabelled_and_update_dates_stay_post_dates():
    assert read_date("124060 04/12/2026 hkd 96k", 12, 2026).year is None
    assert read_date("update 12/12/2026 124060 hkd 96k", 12, 2026).year is None


def test_date_of_today_reaches_the_row():
    row = _row("Rolex Submariner 124060, date of today (05/12/2026), full set, new/unworn\n€11.900 shipped", "124060")
    assert row["Monat/Jahr"] == "12/26"
    assert row["Preis"] == "11,900 EUR"


# --- 4. audit: a "2026.10y" date line is no watch line --------------------------------------------------

@pytest.mark.parametrize("tok", ["2026.10y", "2025-09", "10.2026", "2026.n10"])
def test_year_month_tokens_are_no_references(tok):
    assert pa.ref_tokens(tok) == []


def test_audit_block_accepts_a_date_line_between_reference_and_price():
    lines = ["Omega 210.30.42.20.03.001", "2026.09y", "New full set", "58000hkd or 7400usdt"]
    order = {"ws_code": "210.30.42.20.03.001", "reference": "210.30.42.20.03.001", "price": 58000.0,
             "currency": "HKD"}
    assert pa.check_block(order, "\n".join(lines), lines) == []
