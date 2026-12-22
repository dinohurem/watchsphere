"""Parser audit of 22 Dec 2026: block lists whose watches are written by name, 'OHK$' glued to the amount, and two
audit false alarms (the arrival day '12/28🇭🇰' read as the year 2028, 'OHK$' not seen as HKD).

The lines are those of the audit email, the watches around them written by hand."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc
from app.services.parser_audit import audit_order

HK = "+852 5555 0100"


def _w(ws_code, brand, reference, dial="", aliases=()):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference,
                       "dial": dial, "bracelet": "", "aliases": list(aliases), "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("Elegante 48 Titalyt Black", "F.P.Journe", "ELHT", "Black", ["Elegante Titalyt 48mm Black"]),
    _w("116400GV Blue", "Rolex", "116400GV", "Blue"),
    _w("5711/1A Blue", "Patek Philippe", "5711/1A", "Blue"),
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
    txt = f"[22.12.26, 10:00:00] {HK}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    return sorted((r.get("WS-Code") or "", r.get("Monat/Jahr"), r.get("Preis")) for rows in out.values() for r in rows)


UNKNOWN = "MTR.PCK05-004-079T\n2016y NOS\nHKD880K"
ELEGANTE = "F.P.Journe Elegante Titalyt 48mm Black ELHT\nN12-2026\nUSDT198k"
LINESPORT = "F.P.Journe LineSport Yellow\n2022y Used\nHKD1.62m"
KNOWN = "116400GV Blue\nNEW N10/21\nHKD 117,100"
WANT = ("Elegante 48 Titalyt Black", "12/26", "198,000 USD")


@pytest.mark.parametrize("sep", ["\n", "\n\n"])
def test_a_block_list_by_name_keeps_each_watch_apart(sep):
    assert _rows(sep.join([UNKNOWN, ELEGANTE, LINESPORT])) == [
        ("", "2016", "880,000 HKD"), ("", "2022", "1,620,000 HKD"), WANT]


def test_a_block_list_by_name_next_to_a_known_reference():
    assert _rows("\n".join([KNOWN, ELEGANTE, LINESPORT])) == [
        ("", "2022", "1,620,000 HKD"), ("116400GV Blue", "10/21", "117,100 HKD"), WANT]


@pytest.mark.parametrize("text", [
    "Rolex Submariner Black dial\n2024 full set\nHKD 90k\nLocated Hong Kong\nUSDT 11.5k",      # no second watch
    "F.P.Journe Elegante Titalyt 48mm Black\nN12-2026\nHKD 1.54m\nUSDT198k",                 # one watch, two currencies
    "HKD 880k\nF.P.Journe Elegante Titalyt 48mm Black\nHKD 1.62m\nF.P.Journe LineSport Yellow",  # price first
])
def test_other_layouts_are_not_cut_by_name(text):
    assert svc._named_price_blocks(text.split("\n"), {}, {}) is None


LINE_5711 = "5711/1A Blue Used 2018 Full Set Full Link,OHK$1007000 USDT 129000"


def test_a_letter_glued_to_the_hk_dollar_sign():
    assert _rows(LINE_5711) == [("5711/1A Blue", "2018", "1,007,000 HKD")]


def _audit(**order):
    return [f["code"] for f in audit_order({"_id": "x", "order_type": "sell", **order})]


def test_audit_a_letter_glued_to_the_hk_dollar_sign():
    order = dict(ws_code="5711/1A Blue", reference="5711/1A", source_text=LINE_5711, year=2018, price=1007000)
    assert _audit(currency="HKD", **order) == []


def test_audit_an_arrival_day_is_no_card_year():
    order = dict(ws_code="15551ST Ice Blue", reference="15551ST", watch_month=12, price=545000, currency="HKD",
                 source_text="Incoming stock 🇭🇰\n15551st ice blue n12 545k\n12/28🇭🇰")
    assert _audit(year=2026, **order) == []
    # a wrong year next to a real card year is still found
    order["source_text"] = "Incoming stock 🇭🇰\n15551st ice blue 545k\n12/2023"
    assert "YEAR_NOT_IN_LINE" in _audit(year=2021, **order)
