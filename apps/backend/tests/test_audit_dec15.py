"""Parser audit of 15 Dec 2026: a year behind a glued '$' is no price, a 'PP' glued to a Patek reference, and
three audit false alarms (',22y', a bare amount under a watch line without a price, findings without the message).

Every line below is written by hand, none is a production row."""
import asyncio
import json

import pytest

from app.services import parser_audit as pa
from app.services import wtb_wts_service as svc

HK = "+852 5555 0100"
LB = "+961 70 555 010"


def _w(ws_code, brand, reference):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference,
                       "dial": "", "bracelet": "", "aliases": [], "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("226627", "Rolex", "226627"),
    _w("126610LN", "Rolex", "126610LN"),
    _w("5738/1R", "Patek Philippe", "5738/1R-001"),
    _w("5212A", "Patek Philippe", "5212A-001"),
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


def _rows(text, phone=HK):
    txt = f"[08.12.26, 10:00:00] {phone}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    return [r for rows in out.values() for r in rows]


def _row(text, ws_code, phone=HK):
    rows = [r for r in _rows(text, phone) if r.get("WS-Code") == ws_code]
    assert len(rows) == 1, rows
    return rows[0]


def _order(text, ws_code, reference, price, currency, year, month=None):
    return {"ws_code": ws_code, "reference": reference, "price": price, "currency": currency, "year": year,
            "watch_month": month, "source_text": text, "order_type": "sell", "parser_rev": pa.PARSER_REV}


# --- a year behind a glued currency sign ---------------------------------------------------------------

@pytest.mark.parametrize("text,date,price", [
    ("226627 21000$ 2026", "2026", "21,000 USD"),
    ("226627 21000$ 2025 new", "2025", "21,000 USD"),
    ("226627 2026 21000$", "2026", "21,000 USD"),
])
def test_a_year_behind_an_amount_with_a_glued_dollar_sign(text, date, price):
    row = _row(text, "226627", LB)
    assert (row["Monat/Jahr"], row["Preis"]) == (date, price)


def test_a_dollar_sign_in_front_of_an_amount_is_still_the_price():
    row = _row("126610LN 2024 $ 21000", "126610LN")
    assert (row["Monat/Jahr"], row["Preis"]) == ("2024", "21,000 HKD")


# --- 'PP' glued to the Patek reference ---------------------------------------------------------------------

def test_pp_glued_to_the_reference_is_the_patek_reference():
    row = _row("PP5738/1R-001,2025 new💰505000hkd", "5738/1R")
    assert (row["Monat/Jahr"], row["Preis"]) == ("2025", "505,000 HKD")


def test_a_list_of_pp_glued_references_keeps_every_line_its_own_month():
    rows = _rows("PP5738/1R-001,2025 new💰505000hkd\nPP5212A-001,2025/12 new💰400000hkd")
    got = sorted((r["Preis"], r["Monat/Jahr"]) for r in rows)
    assert got == [("400,000 HKD", "12/25"), ("505,000 HKD", "2025")]


@pytest.mark.parametrize("text", ["Apple 5000 mAh", "ppm 5212", "app5212A"])
def test_pp_is_only_split_off_in_front_of_a_patek_shaped_reference(text):
    assert svc._clean_message(text) == text


# --- audit false alarms --------------------------------------------------------------------------------

def test_a_two_digit_year_after_a_comma_is_a_written_year():
    assert pa.written_years("🔥RM65-01 blk ntpt,22y full set 300000 usdt") == {2022}
    assert pa.written_years("1,22y") == set()
    order = _order("🔥RM65-01 blk ntpt,22y full set 300000 usdt", "RM65-01 Black", "RM65-01", 300000, "USD", 2022)
    assert not pa.audit_order(order)


@pytest.mark.parametrize("text,ws,ref,price,year,month", [
    ("RM037 RG snow black lips\n2026 new 305000", "RM037 RG Snow", "RM037", 305000, 2026, None),
    ("5200-0153-B52A\n2026-N12 144000-42", "5200 0153", "5200BR/0153", 144000, 2026, 12),
])
def test_a_bare_amount_under_a_watch_line_without_price_is_that_watchs(text, ws, ref, price, year, month):
    assert not pa.audit_order(_order(text, ws, ref, price, "HKD", year, month))


def test_a_bare_reference_under_a_priced_watch_line_is_still_another_watch():
    text = "RM011 black usdt:300000\n2026 new 126610\nRM037 white usdt:200000"
    order = _order(text, "RM037 White", "RM037", 200000, "USD", 2026)
    assert [f["code"] for f in pa.audit_order(order)] == ["YEAR_FROM_NEIGHBOR_LINE"]


def test_a_finding_carries_the_whole_message_and_the_photo_flag():
    text = "126610LN black hkd 108000\n5212A white 2019 hkd 300000"
    order = {**_order(text, "126610LN", "126610LN", 108000, "HKD", 2019), "date_from_photo": True}
    findings = pa.audit_order(order)
    assert findings and findings[0]["source_text"] == text and findings[0]["date_from_photo"] is True
    lines = pa.email_lines({"checked": 1, "hours": 24, "total_findings": 1, "counts": {findings[0]["code"]: 1},
                            "examples": {findings[0]["code"]: findings}, "stale_counts": {}})
    assert any("[date from photo]" in ln for ln in lines)
