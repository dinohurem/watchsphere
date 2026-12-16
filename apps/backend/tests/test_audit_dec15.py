"""Parser audit of 15 Dec 2026: a sentence end is no month, a year behind '$' or in front of a payment
currency stays the year, a one-digit capitals model code and glued brand initials are read, a priced line
above a complete listing is another watch's, plus the audit's own false alarms.

Every line below is written by hand, none is a production row."""
import asyncio
import json

import pytest

from app.services import parser_audit as pa
from app.services import wtb_wts_service as svc

HK = "+852 5555 0100"


def _w(ws_code, brand, reference, aliases=()):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference,
                       "dial": "", "bracelet": "", "aliases": list(aliases), "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("126610LN", "Rolex", "126610LN"),
    _w("5212A", "Patek Philippe", "5212A"),
    _w("9738/1R", "Patek Philippe", "9738/1R", ["9738-1R", "9738 1R"]),
    _w("9740/1G", "Patek Philippe", "9740/1G", ["9740 1G"]),
    _w("RM011", "Richard Mille", "RM011"),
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
    return [(b, r) for b, rows in out.items() for r in rows]


def _row(text, ws_code):
    rows = [r for _b, r in _rows(text) if r.get("WS-Code") == ws_code]
    assert len(rows) == 1, rows
    return rows[0]


# --- parser ------------------------------------------------------------------------------------------------

def test_a_sentence_end_before_the_year_is_no_month():
    row = _row("new 5212A white Limited to 7. 2024 - 1.11m hkd", "5212A")
    assert (row["Monat/Jahr"], row["Preis"]) == ("2024", "1,110,000 HKD")


def test_a_year_behind_a_dollar_glued_to_the_amount():
    row = _row("5212A  31000$ 2025", "5212A")
    assert row["Monat/Jahr"] == "2025"


def test_a_year_in_front_of_a_payment_currency_with_the_price_later():
    row = _row("5212A white 2023 USDT full set HKD 301K", "5212A")
    assert (row["Monat/Jahr"], row["Preis"]) == ("2023", "301,000 HKD")


def test_a_one_digit_capitals_code_below_keeps_its_condition():
    row = _row("BRAND ONE\n5212A N5 Full set\nHKD 301k\nBRAND TWO\nX8ABCD 2024 USED FULL SET\nHKD 1.1m", "5212A")
    assert (row["Monat/Jahr"], row["Zustand"], row["Preis"]) == ("05/26", "Unworn", "301,000 HKD")


@pytest.mark.parametrize("line,ws_code", [("PP9738/1R-001 2025 new hkd 501000", "9738/1R"),
                                          ("pp9740/1G-001 2025 new hkd 2.01m", "9740/1G")])
def test_brand_initials_glued_to_the_reference(line, ws_code):
    assert _row(line, ws_code)["WS-Code"] == ws_code


def test_glued_brand_lines_keep_their_own_month():
    text = "PP9738/1R-001,2025 new hkd 501000\nPP9740/1G-001 N12/2026 new hkd 2.01m"
    assert _row(text, "9738/1R")["Monat/Jahr"] == "2025"
    assert _row(text, "9740/1G")["Monat/Jahr"] == "12/26"


def test_a_priced_line_above_a_complete_listing_is_not_its_offer():
    rows = [r for _b, r in _rows("Nickname 2018 HKD:200100\nUsed 126610LN black 2017 HKD:150100")
            if r.get("WS-Code") == "126610LN"]
    assert [(r["Monat/Jahr"], r["Preis"]) for r in rows] == [("2017", "150,100 HKD")]


@pytest.mark.parametrize("above", ["XY-01 2024 HKD:7000100", "New XY-01 N4/2026 Usdt:860,100",
                                   "Some Maker Octa 2020 full set 251k usdt"])
def test_a_priced_line_above_naming_another_watch_stays_its_own_listing(above):
    rows = _rows(f"{above}\n126610LN black 2025 HKD:150100")
    mine = [(r["Monat/Jahr"], r["Preis"]) for _b, r in rows if r.get("WS-Code") == "126610LN"]
    assert mine == [("2025", "150,100 HKD")]
    assert len(rows) == 2          # the line above is not dropped either


# --- audit false alarms -------------------------------------------------------------------------------------

def _order(ws_code, reference, year, month, price, currency, text):
    return {"ws_code": ws_code, "reference": reference, "year": year, "watch_month": month, "price": price,
            "currency": currency, "source_text": text, "order_type": "sell", "created_at": None}


def _codes(order):
    return [f["code"] for f in pa.audit_order(order)]


def test_a_two_digit_year_after_a_comma():
    assert pa.written_years("RM011 blk ntpt,22y full set 300100 usdt") == {2022}
    assert _codes(_order("RM011", "RM011", 2022, None, 300100, "USD", "RM011 blk ntpt,22y full set 300100 usdt")) == []


def test_a_year_then_a_decimal_price_is_no_month():
    assert pa.written_months("Limited to 7. 2024 - 1.30m usdt") == set()


@pytest.mark.parametrize("text,year,month,price", [
    ("*40MM*\n126610LN black oys\nW11 73100", 2026, 11, 73100),
    ("126610LN black\n2026 new 305100", 2026, None, 305100),
    ("HEADER\nOTHER\n126610LN\nN12    409100-22", 2026, 12, 319098),
])
def test_a_price_number_under_the_watch_line_is_no_other_watch(text, year, month, price):
    assert _codes(_order("126610LN", "126610LN", year, month, price, "HKD", text)) == []


def test_a_one_digit_capitals_code_is_a_watch_line():
    text = "HEADER\n5212A N5 Full set\nHKD 301k\nX8ABCD 2024 USED FULL SET\nHKD 1.1m"
    assert _codes(_order("5212A", "5212A", 2026, 5, 301000, "HKD", text)) == []


def test_the_price_above_the_watch_line_with_another_currency_below():
    text = "💥2680100 HKD\nMaker\n5212A white\n2023Year fullest\n💥395100 USDT\n\n💥525100 HKD\n126610LN\nnaked\n💥82100 USDT"
    assert _codes(_order("126610LN", "126610LN", None, None, 525100, "HKD", text)) == []


def test_named_listings_below_a_priced_line_keep_their_year_and_price():
    text = ("Maker\n🟢 Used 126610LN black 2020y full set 100k hkd\n🟢 Used 5212A white roma naked$210100\nBrand One\n"
            "🟢 Used Some Maker,Enamel Tourbillon,PT,Artwork~naked 400k hkd\nBrand Two\n"
            "🟢 Used Oldname Ref. 999.9.99 1993y full set 550k hkd\nBrand Three")
    row = _row(text, "5212A")
    assert (row["Monat/Jahr"], row["Preis"]) == ("", "210,100 HKD")


def test_a_word_glued_to_the_dollar_sign_is_a_priced_line():
    assert svc._line_has_price("5212A white naked$210100")
    assert svc._line_has_price("5212A white HK$210100")


def test_a_currency_code_glued_to_the_dollar_sign_keeps_its_currency():
    row = _row("5212A (Like New 2024) - USD$780,100\n126610LN (2022) - USD$310,100", "5212A")
    assert row["Preis"] == "780,100 USD"


def test_price_talk_is_no_listing_of_its_own():
    text = "Our price: *$54,100* ( price is negotiable )\nSOME MAKER 41MM BLACK DIAL 5212A\nContact for details"
    assert _row(text, "5212A")["Preis"] == "54,100 HKD"   # a bare $ from a +852 number


# --- Dec 16 -------------------------------------------------------------------------------------------------

def test_a_currency_code_typed_twice_is_one_currency():
    assert _row("126610LN N11 $107,600HKDHKD", "126610LN")["Preis"] == "107,600 HKD"


def test_the_gold_purity_after_a_reference_is_no_discount():
    row = _row('2004 Maker "Nick" 5212A - 18ct White Gold Green Stone. $73,100', "5212A")
    assert row["Preis"] == "73,100 HKD"
    assert "Retail" not in (row.get("Bemerkungen") or "")


def test_a_month_code_glued_to_the_price_by_a_comma():
    assert pa.price_in_line(455100, "126610LN blk,2026y❤n5,455.1k hKD")
