"""Parser audit of 11 Dec 2026: one dealer list read two ways (bare "-NN" discount), a condition and years leaking
from neighbour lines, a price taken from the next watch's line, "Usdt" on its own line beating a euro sign.
Every line below is written by hand (numbers changed), none is a production row."""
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
    _w("WSBB0030", "Cartier", "WSBB0030", "Ballon Bleu", {"HK": 57400}),
    _w("WGTA0010", "Cartier", "WGTA0010", "Tank", {"HK": 100000}),
    _w("126529LN", "Rolex", "126529LN", "Daytona"),
    _w("5740/1G", "Patek Philippe", "5740/1G", "Nautilus"),
    _w("124300 Yellow", "Rolex", "124300", "Oyster Perpetual 41"),
    _w("116518LN Paul Newman", "Rolex", "116518LN", "Daytona"),
    _w("7118/1R White", "Patek Philippe", "7118/1R", "Nautilus"),
    _w("4000E/000R-B065", "Vacheron Constantin", "4000E/000R-B065", "Overseas"),
    _w("4200H/222J-B935", "Vacheron Constantin", "4200H/222J-B935", "Overseas"),
    _w("5990/1423G Green", "Patek Philippe", "5990/1423G", "Nautilus Travel Time"),
    _w("103149", "Bvlgari", "103149", "Serpenti"),
    _w("101827", "Bvlgari", "101827", "Serpenti"),
    _w("126610LV", "Rolex", "126610LV", "Submariner"),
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


def _row(text, ws_code):
    rows = [r for r in _gen(text) if r.get("WS-Code") == ws_code]
    assert len(rows) == 1, rows
    return rows[0]


# --- 1. a bare "-NN" after a list price is applied every time ---------------------------------------------

@pytest.mark.parametrize("line,ws,price,remark", [
    # the catalogue list price (57,400) is ~16 % above the written number: used to be read as "already net"
    ("WSBB0030 $48200 -16 9/2026", "WSBB0030", "40,488 HKD", "-16% Retail"),
    ("WGTA0010 $104000 -20 7/2026", "WGTA0010", "83,200 HKD", "-20% Retail"),
])
def test_bare_minus_discount_is_applied_whatever_the_catalogue_says(line, ws, price, remark):
    row = _row(line, ws)
    assert row["Preis"] == price
    assert row["Bemerkungen"] == remark


def test_percent_sign_discount_keeps_the_catalogue_list_price_check():
    # written with "%" the number may already be the net price (catalogue list price - 16 %): kept
    assert _row("WSBB0030 $48200 -16%", "WSBB0030")["Preis"] == "48,200 HKD"


def test_audit_accepts_list_price_bare_minus_then_date_when_the_price_applies_it():
    line = "WSBB0030 $48200 -16 9/2026"
    order = {"ws_code": "WSBB0030", "price": 40488.0, "currency": "HKD", "remarks": "-16% Retail"}
    assert pa.check_discount(order, line, [line]) == []


def test_audit_still_flags_a_remark_the_price_does_not_carry():
    line = "WSBB0030 $48200 -16 9/2026"
    order = {"ws_code": "WSBB0030", "price": 48200.0, "currency": "HKD", "remarks": "-16% Retail"}
    assert [f["code"] for f in pa.check_discount(order, line, [line])] == ["DISCOUNT_BARE_MINUS"]


# --- 2. condition ------------------------------------------------------------------------------------------

def test_written_new_beats_the_used_lines_above():
    text = ("New Jacob&Co. Epic X Chrono Tourbillon\nLange 191.032  2021y full set 288,000$HKD / 37,000$USDT\n"
            "Used F.P. Journe Chronometre Bleu 39mm naked 198k usdt\nUsed Greubel Forsey Balancier Convexe S2\n"
            "2017y 342k usdt\nRolex\n126529/ 2026new/ 1.76m")
    row = _row(text, "126529LN")
    assert row["Zustand"] == "Unworn"
    assert row["Monat/Jahr"] == "2026"


def test_new_with_an_old_year_stays_unworn():
    # a deliberate rule: a condition word in the line comes before the year (rule 1 before rule 4)
    row = _row("3⃣5740/1G 2021 New HKD:1745000", "5740/1G")
    assert row["Zustand"] == "Unworn"
    assert row["Monat/Jahr"] == "2021"


def test_unknown_watch_with_remark_line_does_not_donate_used_and_price():
    text = "⌚ PAM01313\nused full set\nhkd 64500\nVACHERON CONSTANTIN\n⌀4000E/000R-B065\n2025 new\nhkd 255000"
    row = _row(text, "4000E/000R-B065")
    assert row["Preis"] == "255,000 HKD"
    assert row["Zustand"] == "Unworn"


def test_unreferenced_named_watch_line_above_does_not_donate_used():
    text = "JLC Used Master Grande Tradition Gyrotourbillon 430k usdt\nVC\nNew 4200H/222J-B935 N7/2026y 562k hkd"
    row = _row(text, "4200H/222J-B935")
    assert row["Zustand"] == "Unworn"
    assert row["Monat/Jahr"] == "07/26"


# --- 3. year -----------------------------------------------------------------------------------------------

def test_year_of_a_known_watch_is_not_the_year_of_an_unknown_one_above():
    text = ("79360 Only Watch\n$118,000 single watch\n116234 Blue Index Oys 2013\n$58,800 PVC card\n"
            "124300 Yellow 2023\n$126,000 NFC card")
    row = _row(text, "124300 Yellow")
    assert row["Monat/Jahr"] == "2023"
    assert row["Preis"] == "126,000 HKD"


def test_year_and_month_of_other_brands_lines_do_not_reach_the_rolex_line():
    text = (".\n--ULYSSE NARDIN\n-1183-170 $117000 8/2026\n-263-68-3/42 $119000 NAKED\n.\n--URWERK\n.\n--ZENITH\n"
            "ROLEX\n116518ln Paul Newman $331000 (nos 2022y)")
    rows = [r for r in _gen(text) if r.get("WS-Code") == "116518LN Paul Newman"]
    assert [(r["Monat/Jahr"], r["Preis"]) for r in rows] == [("2022", "331,000 HKD")]


def test_labelled_full_date_is_the_card_date():
    d = read_date("7118/1R white date 28/10/2026 fullset.", 12, 2026)
    assert (d.year, d.month) == (2026, 10)
    row = _row("7118/1R white date 28/10/2026 fullset. 139k usdt", "7118/1R White")
    assert row["Monat/Jahr"] == "10/26"


def test_unlabelled_full_date_stays_a_post_date():
    assert read_date("126610LN 04/12/2026 hkd 96k", 12, 2026).year is None


def test_audit_reads_a_year_glued_to_the_currency():
    assert pa.written_years("15510ST.OO.1320ST.06 22yHK$198,500") == {2022}
    line = "15510ST.OO.1320ST.06 22yHK$198,500"
    order = {"year": 2022, "source_text": line, "ws_code": "X", "price": 198500}
    assert pa.check_year(order, line, [line]) == []


# --- 4. price ----------------------------------------------------------------------------------------------

def test_reference_written_with_a_space_is_no_price():
    info = svc.price_info("P.p 5990 1423g 2024 new\nP.p 5205 010r 2026 new", "HK")
    assert info["price"] is None
    assert svc.price_info("P.p 5990 1423g 2024 new", "HK")["price"] is None


def test_list_price_discount_line_below_an_unknown_reference_is_not_its_price():
    text = "Bvlgari 103149\n168000-25%\nBvlgari 102971\n112500- 25%"
    row = _row(text, "103149")
    assert row["Preis"] == "126,000 HKD"


def test_reference_number_is_not_the_price_of_the_discount_list():
    text = "Bvlgari 101827\n79800-25%\nBvlgari 103511\n91000-25%\nBvlgari 103951\n118000-24%"
    row = _row(text, "101827")
    assert row["Preis"] == "59,850 HKD"


# --- 5. the rest -------------------------------------------------------------------------------------------

def test_euro_sign_beats_a_usdt_label_on_the_line_above():
    text = "Starbucks 126610LV\n2022, new, full set\nUsdt\n11.900€"
    row = _row(text, "126610LV")
    assert row["Preis"] == "11,900 EUR"


def test_audit_retail_line_is_no_watch_line():
    lines = ["6663-3642-55B", "HKretail 176000", "42%HKD102080"]
    order = {"ws_code": "6663 3642", "price": 102080.0, "currency": "HKD"}
    text = "\n".join(lines)
    assert pa.check_block(order, text, lines) == []
