"""Parser audit of 14 Dec 2026: an unknown watch's date, condition or price never goes to the known watch next
to it, a currency label in front of '=$' declares the amount's currency, and four audit false alarms.

Every line below is written by hand, none is a production row."""
import asyncio
import json

import pytest

from app.services import parser_audit as pa
from app.services import wtb_wts_service as svc

HK = "+852 5555 0100"


def _w(ws_code, brand, reference):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference,
                       "dial": "", "bracelet": "", "aliases": [], "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("126610LN", "Rolex", "126610LN"),
    _w("5212A", "Patek Philippe", "5212A"),
    _w("RM011", "Richard Mille", "RM011"),
    _w("15510ST", "Audemars Piguet", "15510ST.OO.1320ST.06"),
    json.dumps({"ws_code": "126233VI Green Jub", "brand": "Rolex", "model": "Datejust 36", "reference": "126233",
                "dial": "Green VI", "bracelet": "Jubilee", "aliases": ["126233VIIX Green Jub"],
                "oem_references": [], "list_prices": {}, "status": "active", "cover_image": ""}),
    json.dumps({"ws_code": "126233 Green Index Jub", "brand": "Rolex", "model": "Datejust 36", "reference": "126233",
                "dial": "Green Index", "bracelet": "Jubilee", "aliases": ["126233 Green Jub"],
                "oem_references": [], "list_prices": {}, "status": "active", "cover_image": ""}),
    json.dumps({"ws_code": "116505 Sundust", "brand": "Rolex", "model": "Daytona", "reference": "116505",
                "dial": "Pink", "bracelet": "Oyster", "aliases": ["116505 Pink"],
                "oem_references": [], "list_prices": {}, "status": "active", "cover_image": ""}),
    json.dumps({"ws_code": "116505A Sundust", "brand": "Rolex", "model": "Daytona", "reference": "116505",
                "dial": "Pink Baguette", "bracelet": "Oyster", "aliases": ["116505 Pink Baguette"],
                "oem_references": [], "list_prices": {}, "status": "active", "cover_image": ""}),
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


# --- an unknown watch's lines stay its own ---------------------------------------------------------------

def test_unknown_reference_lines_with_price_below_are_not_the_known_watchs():
    text = "* 999991 black\nN11/26 // HKD91,000\n* 999992 brown\nN11/26 // HKD141,000\n* 126610LN green\nW10/26 // HKD120,000"
    row = _row(text, "126610LN")
    assert (row["Monat/Jahr"], row["Preis"]) == ("10/26", "120,000 HKD")


def test_unknown_watch_year_line_above_does_not_beat_the_own_year():
    row = _row("~999993 silver fluted jub\n2012 66k\n~126610LN black oys 2022 61k", "126610LN")
    assert (row["Monat/Jahr"], row["Preis"]) == ("2022", "61,000 HKD")


def test_capitals_model_code_line_keeps_its_year_and_condition():
    text = "Some Maker ABCDEF03GHIJK-A\n2020y Used Usdt 30500\nOther Maker Long Model Name 1931y Naked PM price\nRolex 126610LN NOS 2024 HK$150,000"
    row = _row(text, "126610LN")
    assert (row["Monat/Jahr"], row["Zustand"], row["Preis"]) == ("2024", "Unworn", "150,000 HKD")


def test_unknown_reference_line_with_month_and_price_above():
    row = _row("999994 olive green jub n10 136100\n126610LN black n9 118000", "126610LN")
    assert row["Monat/Jahr"] == "09/26"


def test_unknown_reference_with_condition_month_and_discount_above():
    row = _row("Maker\n999995 NOS N8 133100 -28%\nOTHER\nBRAND\n5212A 60100 -40%", "5212A")
    assert row["Monat/Jahr"] == ""
    assert "-28%" not in (row.get("Bemerkungen") or "")


def test_complete_listing_lines_of_unknown_models_above_a_priced_known_line():
    text = ("*New AB-01 Long Name N11 HKD:3300100\n*New XY-01 N4/2026 Usdt:880,100\n*Used 99-04 pink 25y full set 553k usdt\n"
            "*Used RM011 white only watch usdt:265100")
    row = _row(text, "RM011")
    assert (row["Monat/Jahr"], row["Zustand"], row["Preis"]) == ("", "Used", "265,100 USD")


def test_a_bare_year_condition_line_below_the_watch_is_still_its_own():
    row = _row("126610LN black hkd 108000\n2021y Used full set", "126610LN")
    assert (row["Monat/Jahr"], row["Zustand"]) == ("2021", "Used")


def test_a_header_year_still_applies_to_a_lone_watch():
    row = _row("Header line\nNew 2026 full set\n5212A white hkd 300000", "5212A")
    assert row["Monat/Jahr"] == "2026"


# --- 'usd=$' declares the currency ------------------------------------------------------------------------

@pytest.mark.parametrize("text,price", [
    ("RM011 Black new 2026 usd=$$670K", "670,000 USD"),
    ("RM011 Black new 2026 usd=$670K", "670,000 USD"),
    ("RM011 Black new 2026 $670K", "670,000 HKD"),
])
def test_currency_label_with_equals_and_dollar_signs(text, price):
    row = _row(text, "RM011")
    assert (row["Monat/Jahr"], row["Preis"]) == ("2026", price)


# --- audit false alarms --------------------------------------------------------------------------------

def test_a_posting_day_with_ordinal_is_no_year():
    assert pa.written_years("Dec 13rd") == set()
    assert pa.written_years("Dec 2025") == {2025}


def test_a_condition_glued_to_a_year_is_no_reference():
    assert pa.ref_tokens("Looking for full set new2026") == []
    assert pa.ref_tokens("5212A white") == ["5212A"]


@pytest.mark.parametrize("line,cur", [("1.540.100 HK", "HKD"), ("retail: 535100 hkd -30% /48600u", "USD")])
def test_audit_reads_hk_and_slash_u_amounts(line, cur):
    assert cur in pa.written_currencies(line)


def test_two_currencies_on_the_block_are_not_a_mismatch():
    order = {"ws_code": "5212A", "reference": "5212A", "price": 1540100, "currency": "HKD", "year": 2026,
             "source_text": "5212A White //\nNew -2026\n1.540.100 HK\n730.100 aed", "order_type": "sell"}
    assert not [f for f in pa.audit_order(order) if f["code"] == "CURRENCY_MISMATCH"]


# --- random sample of 14 Dec ------------------------------------------------------------------------------

def test_condition_slash_two_digit_year():
    row = _row("-15510ST.OO.1320ST.06. New/26 1.11M HKD", "15510ST")
    assert (row["Monat/Jahr"], row["Zustand"]) == ("2026", "Unworn")


def test_a_bracelet_size_is_no_month():
    row = _row("Maker 5212A - box paper - year 2021 - strap for wrist 17,5/19 cm\n*€ 7.100* + ship", "5212A")
    assert row["Monat/Jahr"] == "2021"


@pytest.mark.parametrize("line", ["126610LN\n2012 Fresh Service -2 Link\n11.100€", "126610LN 2012 just serviced 11.100€"])
def test_a_fresh_service_is_used(line):
    assert _row(line, "126610LN")["Zustand"] == "Used"


def test_a_misspelt_baguette_still_names_the_baguette_variant():
    assert _row("Daytona 116505 pink baquette like new 2014 €41.100", "116505A Sundust")["WS-Code"] == "116505A Sundust"


# --- weekly hand check of 14 Dec ---------------------------------------------------------------------------

def test_ninety_percent_stickers_is_no_used_grade():
    row = _row("Maker Model|126610LN|11/2026|New/Unworn/95%Stickers|Box - 11.100€", "126610LN")
    assert row["Zustand"] == "Unworn"


def test_a_watch_named_in_words_below_keeps_its_price_year_and_condition():
    rows = [r for r in _rows("5212A $301,000 hkd 09/26\nXYZ 48mm titanium diamond\n$1,010,000 hkd Used 2020")
            if r.get("WS-Code") == "5212A"]
    assert [(r["Monat/Jahr"], r["Zustand"], r["Preis"]) for r in rows] == [("09/26", "Unworn", "301,000 HKD")]


def test_vixi_glued_to_the_reference_is_the_viix_dial():
    assert _row("126233vixi green jub hkd 150k n10", "126233VI Green Jub")["WS-Code"] == "126233VI Green Jub"


def test_a_brand_new_size_header_still_gives_the_condition():
    row = _row("*SOME STOCKS UPDATE*\n(HKD)\n*( BRAND NEW ) (40MM)*\n126610LN W10 $64.1k", "126610LN")
    assert (row["Monat/Jahr"], row["Zustand"]) == ("10/26", "Unworn")
