"""Remaining field-extraction bugs found on live offers (Dec 2026), each written from the real text."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc


def _w(ws_code, reference, brand="Rolex", oem=()):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "M", "reference": reference, "dial": "",
                       "bracelet": "", "aliases": [], "oem_references": list(oem), "list_prices": {}, "status": "active"})


CATALOG = "\n".join([
    _w("4600V/200A-H127", "4600V/200A-H127", "Vacheron Constantin"),
    _w("4000E/000R-B065", "4000E/000R-B065", "Vacheron Constantin"),
    _w("116503 Black", "116503"),
    _w("126518LN", "126518LN"),
    _w("228348 Black", "228348"),
    _w("5230P", "5230P-001", "Patek Philippe"),
    _w("5711/1R-001", "5711/1R-001", "Patek Philippe"),
    _w("103905", "103905", "Cartier"),
    _w("WGTA0235", "WGTA0235", "Cartier"),
    _w("WHSA0042", "WHSA0042", "Cartier"),
    _w("7920V/210A-B546", "7920V/210A-B546", "Vacheron Constantin"),
    _w("7920V/210A-B333", "7920V/210A-B333", "Vacheron Constantin"),
    _w("7920V/210A-B334", "7920V/210A-B334", "Vacheron Constantin"),
    _w("5270P", "5270P-001", "Patek Philippe"),
    _w("124300 Yellow", "124300"),
    _w("228235A Pave", "228235"),
    _w("116518LN Meteorite", "116518LN"),
    _w("W2BB0034", "W2BB0034", "Cartier"),
    _w("RM47", "RM47", "Richard Mille"),
    _w("5167R", "5167R-001", "Patek Philippe"),
    _w("WSTA0030", "WSTA0030", "Cartier"),
    _w("126610LV", "126610LV"),
    _w("126610LN", "126610LN"),
    _w("RM030", "RM030", "Richard Mille"),
    _w("5172G Salmon", "5172G-001", "Patek Philippe"),
    _w("RM11-03 Ultimate", "RM11-03", "Richard Mille"),
    _w("RM07-01 WG Snow Diamond Black Lip", "RM07-01", "Richard Mille"),
    _w("310.32.42.50.04.001", "310.32.42.50.04.001", "Omega"),
    _w("324.23.38.50.02.002", "324.23.38.50.02.002", "Omega"),
    _w("329.30.44.51.04.001", "329.30.44.51.04.001", "Omega"),
])


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    async def none(*a, **k):
        return []

    async def no_peers(ws_codes, rates):
        return {}

    monkeypatch.setattr(svc, "batch_ai_match", none)
    monkeypatch.setattr(svc, "batch_ai_verify", none)
    monkeypatch.setattr(svc, "_load_app_peers", no_peers)


def run(text, mode="WTS", month=12, year=2026):
    txt = f"[08.12.26, 12:38:00] +85200000003: {text}\n"
    res = asyncio.run(svc.process_generation(txt_content=txt, mode=mode, ref_month=month, ref_year=year,
                                             group_name="Test", jsonl_content=CATALOG))
    out = {}
    for bucket in ("matched", "needs_review"):
        for r in res["rows"][bucket]:
            out[r["WS-Code"]] = r
    return out


def line_row(text, needle, mode="WTS"):
    """The row of the listing whose own text contains ``needle`` (any bucket, also unmatched ones)."""
    txt = f"[08.12.26, 12:38:00] +85200000003: {text}\n"
    res = asyncio.run(svc.process_generation(txt_content=txt, mode=mode, ref_month=12, ref_year=2026,
                                             group_name="Test", jsonl_content=CATALOG))
    rows = [r for b in res["rows"].values() for r in b if needle in (r.get("Original Text") or "")]
    assert len(rows) == 1, [r.get("Original Text") for b in res["rows"].values() for r in b]
    return rows[0]


def get(text, ws, **kw):
    rows = run(text, **kw)
    assert ws in rows, list(rows)
    return rows[ws]


# --- bug 1: residual neighbour-line fields (neighbour is a known watch, or the own line has no value) ---

YEAR_CASES = [
    ("Used 4000E/000R-B065 2017y hkd 100k\nNew 4600V/200A-H127 N11/26y 200k hkd", "4600V/200A-H127", "11/26"),
    ("Used 126518LN 2015 hkd 80k\nUsed 116503 Black 2021 HKD 158000", "116503 Black", "2021"),
    ("126518LN 2024 used\n228348 black used fullset hkd 300k", "228348 Black", ""),
    ("5172G salmon\nN10 $458000", "5172G Salmon", "10/26"),
]


@pytest.mark.parametrize("text,ws,my", YEAR_CASES)
def test_year_and_month_come_from_the_own_line(text, ws, my):
    assert get(text, ws)["Monat/Jahr"] == my


MONTH_CASES = [
    ("N8 103905 345000hkd\nWGTA0235 $850000", "WGTA0235"),
    ("103905 N11\nWGTA0235 $850000 N8", "WGTA0235"),
    ("HPI01784 N11\nWHSA0042 2025new $575000hkd -30%", "WHSA0042"),
]


def test_month_not_taken_from_neighbour_103905():
    r = get("WGTA0235 N11 $820000\nN8 103905 345000hkd", "103905")
    assert r["Monat/Jahr"] == "08/26"


def test_month_not_taken_from_neighbour_wgta():
    r = get("103905 N11 345000hkd\n$850000 N8 WGTA0235", "WGTA0235")
    assert r["Monat/Jahr"] == "08/26"
    r = get("103905 N11 345000hkd\nWGTA0235\n$850000 N8", "WGTA0235")
    assert r["Monat/Jahr"] == "08/26"


def test_month_not_taken_from_unknown_line_above_whsa():
    r = get("Used HPI01784 N11 hkd 100k\nWHSA0042 2025new $575000hkd -30%", "WHSA0042")
    assert r["Monat/Jahr"] == "2025"


def test_price_from_own_line_not_neighbour_b333():
    r = get("7920V/210A-B333 hkd244K\n7920V/210A-B546 26y hkd242K", "7920V/210A-B546")
    assert r["Preis"] == "242,000 HKD"


def test_price_own_line_5270p():
    r = get("5711/1R-001 usd 1,180,000\n5270P $1.5m", "5270P")
    assert r["Preis"].startswith("1,500,000")


def test_price_own_line_124300():
    r = get("228235A Pave hkd 122,000\n124300 Yellow $130,000", "124300 Yellow")
    assert r["Preis"].startswith("130,000")


def test_condition_own_line_228235():
    r = get("Used 116518LN hkd 100k\n228235pave2026 new hkd608k", "228235A Pave")
    assert r["Zustand"] == "Unworn"


def test_condition_own_line_116518():
    r = get("💚Used 126518LN sapphire naked 480k usdt\n💚New 116518 mete 2021y 600k hkd ready hk 🏷", "116518LN Meteorite")
    assert r["Zustand"] == "Unworn"


def test_condition_own_line_w2bb0034():
    r = get("Used 103905 hkd 100k\nW2BB0034 5/2025 new hkd 50k", "W2BB0034")
    assert r["Zustand"] == "Unworn"


def test_currency_rm47():
    r = get("RM030 hkd 1.2m\nRM47\nPrice : 2.250.000 usdt", "RM47")
    assert r["Preis"].endswith("USD") or r["Preis"].endswith("USDT"), r["Preis"]


def test_currency_126610lv():
    r = get("126610LN usd 12350\n126610LV 12.350€", "126610LV")
    assert r["Preis"].endswith("EUR"), r["Preis"]


def test_currency_rm030():
    r = get("RM47 hkd 2.1m\nRM030 235k usdt", "RM030")
    assert r["Preis"].endswith("USD"), r["Preis"]


def test_year_not_taken_from_a_known_neighbour_when_own_line_has_none():
    r = line_row("Used 5711/1R-001 2019 hkd 100k\nUsed 5230P-001 naked 359k", "5230P")
    assert (r["Monat/Jahr"], r["Preis"]) == ("", "359,000 HKD")


@pytest.mark.parametrize("text", [
    "Used HPI01784 N11 25y full set HKD:985000\n228348 black used fullset",
    "228348 black used fullset\nUsed HPI01784 N11 25y full set HKD:985000",
    "💚Used 16599 sapphire naked 480k usdt\n228348 black used fullset",
])
def test_own_line_without_price_or_date_gets_nothing_from_an_unknown_neighbour(text):
    # the unknown watch's line was merged back into the listing when the own line had no price of its own
    r = line_row(text, "228348")
    assert (r["Monat/Jahr"], r["Preis"]) == ("", "")
    assert "HPI01784" not in r["Original Text"] and "16599" not in r["Original Text"]


# --- bug 2: a header date is never a watch date ---

@pytest.mark.parametrize("hdr", ["7/12/2026", "2026/12/02", "08/12/2026", "8.12.2026", "07-12-2026"])
def test_header_date_is_not_a_watch_date(hdr):
    r = get(f"{hdr}\n5172G salmon N10 $458000", "5172G Salmon")
    assert r["Monat/Jahr"] == "10/26"


def test_header_date_without_own_date():
    r = get("7/12/2026\n5172G salmon $458000", "5172G Salmon")
    assert r["Monat/Jahr"] == ""


# --- bug 3 / 4: price from reference digits; glued price+currency ---

@pytest.mark.parametrize("text", [
    "Omega Super, 324.23.38.50.02.002",
    "Omega, Super Series 310.32.42.50.04.001 Back Transparent Edition",
])
def test_no_price_from_reference_digits(text):
    # '02.002' / '04.001' of the reference read as 2,002 / 4,001 let an AI verdict "confirm" a price
    assert svc._price_values_in_text(text) == set()
    assert not svc.price_in_text("4001", text) and not svc.price_in_text("2002", text)
    assert svc.extract_price_from_line(text) == (None, None)


def test_real_price_next_to_a_dotted_reference_still_counts():
    assert svc._price_values_in_text("Omega 310.32.42.50.04.001 6,800 usd\n2.250.000 usdt") == {6800, 2250000}


def test_reference_digits_before_a_currency_word_are_no_price():
    # '103905 hkd 100k': the currency belongs to 100k, 103905 is the reference
    r = get("Used 103905 hkd 100k\nW2BB0034 5/2025 new hkd 50k", "103905")
    assert r["Preis"] == "100,000 HKD"


@pytest.mark.parametrize("price,exp", [("6800USD", "6,800 USD"), ("16100USD", "16,100 USD")])
def test_price_glued_to_currency_on_own_line(price, exp):
    r = get(f"Omega 329.30.44.51.04.001\n{price}", "329.30.44.51.04.001")
    assert r["Preis"] == exp


def test_price_line_of_two_glued_prices_is_not_a_foreign_watch():
    # '618000hkd    78800USDT' is the price of the line above, not another watch's listing
    r = get("5167R  naked  55*****\n618000hkd    78800USDT", "5167R")
    assert r["Preis"] == "618,000 HKD"
    assert "618000hkd" in r["Original Text"]


def test_glued_hkd_price_on_its_own_line():
    r = get("wsta0030 2021 used full set\n17000hkd", "WSTA0030")
    assert (r["Monat/Jahr"], r["Preis"]) == ("2021", "17,000 HKD")


# --- bug 5: RM with a space ---

def test_rm_with_space_is_a_reference():
    r = get("RM 11-03 ultimate\n$365k", "RM11-03 Ultimate")
    assert r["Preis"].startswith("365,000")
    # in a two-line list the RM line is its own listing, with its own year (not '11-03' as a date)
    r = line_row("🌹Used RM 11-03 ultimate 2020y 365k usdt\n🌹Used RM07-01 wg snow black lip naked 284k usdt", "RM 11-03")
    assert (r["Monat/Jahr"], r["Preis"]) == ("2020", "365,000 USD")


def test_rm_with_space_date_mask_does_not_swallow_it():
    wi = asyncio.run(svc.build_watch_index(CATALOG))
    assert svc.find_references("Used RM 11-03 ultimate 2020y 365k usdt", wi) == ["RM11-03"]
    assert svc.find_references("RM 11-03", wi) == ["RM11-03"]
    assert svc.extract_month_year_from_text("RM 11-03 ultimate") is None


# --- bug 6: 7920V/210A-B334 hkd 300K ---

def test_300k_is_300000():
    r = get("7920V/210A-B334 26y hkd 300K", "7920V/210A-B334")
    assert r["Preis"] == "300,000 HKD"


# --- bug 7: a sale-side message is not a buy request ---

@pytest.mark.parametrize("mode", ["WTS", "WTB"])
@pytest.mark.parametrize("text", ["Please offer me only watches under 11k", "Please offer me only watches under 11k euro"])
def test_offer_me_only_watches_under_is_no_offer(text, mode):
    txt = f"[08.12.26, 12:38:00] +85200000003: {text}\n"
    res = asyncio.run(svc.process_generation(txt_content=txt, mode=mode, ref_month=12, ref_year=2026,
                                             group_name="Test", jsonl_content=CATALOG))
    for bucket in ("matched", "needs_review", "not_in_database", "aftermarket"):
        assert res["rows"][bucket] == []


def test_a_priced_watch_without_reference_is_still_an_offer():
    txt = "[08.12.26, 12:38:00] +85200000003: Rolex Daytona panda 150k\n"
    res = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test", jsonl_content=CATALOG))
    assert len(res["rows"]["not_in_database"]) == 1
