"""Parser audit of 17 Dec 2026: block lists with an unknown watch's block, two blocks of one reference, and a
departure date behind the price.

Every line below is written by hand, none is a production row."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc

HK = "+852 5555 0100"


def _w(ws_code, brand, reference, dial=""):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference,
                       "dial": dial, "bracelet": "", "aliases": [], "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("126610LN", "Rolex", "126610LN"),
    _w("116400GV Blue", "Rolex", "116400GV", "Blue"),
    _w("116400GV Black", "Rolex", "116400GV", "Black"),
    _w("278278G Green", "Rolex", "278278G", "Green"),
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
    txt = f"[17.12.26, 10:00:00] {HK}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    return sorted((r.get("WS-Code") or "", r.get("Monat/Jahr"), r.get("Preis")) for rows in out.values() for r in rows)


UNKNOWN = "999999 White Roman Oys\nUSED 2012\nHKD 61,100"
BLUE = "116400GV Blue\nNEW N10/21\nHKD 117,100"
BLACK = "116400GV Black\nNEW N9/2016\nHKD 80,100"
SUB = "126610LN Black\nUSED 2019\nHKD 95,100"
WANT = [("116400GV Black", "09/16", "80,100 HKD"), ("116400GV Blue", "10/21", "117,100 HKD")]


def _numbered(*blocks):
    return "\n".join(f"{n}\t{b}" for n, b in enumerate(blocks, 3))


def test_two_blocks_of_one_reference_are_two_offers():
    assert _rows(f"{BLUE}\n{BLACK}") == WANT


def test_an_unknown_watch_block_above_is_its_own_listing():
    assert _rows(f"{UNKNOWN}\n{BLUE}\n{BLACK}") == [("", "2012", "61,100 HKD")] + WANT


def test_a_numbered_block_list_with_an_unknown_watch_first():
    rows = _rows(_numbered(UNKNOWN, BLUE, BLACK, SUB))
    assert rows == [("", "2012", "61,100 HKD"), ("116400GV Black", "09/16", "80,100 HKD"),
                    ("116400GV Blue", "10/21", "117,100 HKD"), ("126610LN", "2019", "95,100 HKD")]


def test_a_numbered_block_list_with_an_unknown_watch_between():
    rows = _rows(_numbered(SUB, UNKNOWN, BLUE))
    assert rows == [("", "2012", "61,100 HKD"), ("116400GV Blue", "10/21", "117,100 HKD"),
                    ("126610LN", "2019", "95,100 HKD")]


def test_a_departure_date_is_no_card_date():
    assert _rows("278278g green  N12   333k  🛫12-20") == [("278278G Green", "12/26", "333,000 HKD")]


def test_a_form_and_the_dealers_own_words_are_one_piece():
    text = ("[WTS]\nRolex (116400GV)\nYear: 2024\nCondition: New\nPrice: €8,100.00 (EUR)\n"
            "116400GV Blue\nfull set 2024\n€8.3 shipped")
    assert len(_rows(text)) == 1


@pytest.mark.parametrize("line,want", [
    ("126610LN black  11/2026  150100U", ("126610LN", "11/26", "150,100 USD")),
    ("126610LN  Black 2022//Used//HKD//150k", ("126610LN", "2022", "150,000 HKD")),
])
def test_a_one_line_offer_with_a_glued_u_or_double_slashes_is_an_offer(line, want):
    assert _rows(line) == [want]
