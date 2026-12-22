"""Parser audit of 19 Dec 2026: an unknown watch's block above ONE known block (the Dec 17 fix only covered two
or more), and three audit false alarms ('🏷05-25' card date, 'Like new2015', the 'W4' of a Cartier reference).

Every line below is written by hand, none is a production row."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc
from app.services.parser_audit import audit_order, written_months, written_years

HK = "+852 5555 0100"


def _w(ws_code, brand, reference, dial=""):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference,
                       "dial": dial, "bracelet": "", "aliases": [], "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("126610LN", "Rolex", "126610LN"),
    _w("116400GV Blue", "Rolex", "116400GV", "Blue"),
    _w("126528LN", "Rolex", "126528LN"),
    _w("126500LN White", "Rolex", "126500LN", "White"),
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
    txt = f"[19.12.26, 10:00:00] {HK}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    return sorted((r.get("WS-Code") or "", r.get("Monat/Jahr"), r.get("Preis")) for rows in out.values() for r in rows)


UNKNOWN = "999999 White Roman Oys\nUSED 2012\nHKD 61,100"
BLUE = "116400GV Blue\nNEW N10/21\nHKD 117,100"


@pytest.mark.parametrize("sep", [" ", "\t", ". "])
def test_an_unknown_block_above_one_known_block(sep):
    rows = _rows(f"3{sep}{UNKNOWN}\n4{sep}{BLUE}")
    assert rows == [("", "2012", "61,100 HKD"), ("116400GV Blue", "10/21", "117,100 HKD")]


def test_one_known_block_alone_is_unchanged():
    assert _rows(BLUE) == [("116400GV Blue", "10/21", "117,100 HKD")]


def test_a_known_watch_with_its_price_above_is_still_one_offer():
    # no unknown watch name above: nothing to cut off
    assert _rows("HKD 95,100\n126610LN\nUSED 2019") == [("126610LN", "2019", "95,100 HKD")]


def _audit(**order):
    return [f["code"] for f in audit_order({"_id": "x", "order_type": "sell", **order})]


def test_audit_reads_a_card_date_with_a_hyphen():
    assert written_years("126528 Le Mans FS🏷05-25 $1.5m") == {2025}
    assert written_years("5000-0240-O52A hkd 107,500") == set()
    assert _audit(ws_code="126528LN", reference="126528LN", source_text="126528 Le Mans FS🏷05-25 $1.5m",
                  year=2025, watch_month=5, price=1500000, currency="USD") == []


def test_audit_like_new_glued_to_the_year_is_used():
    line = "Like new2015 Fullset rm61-01 black ceramic white road 1670000hkd/213000u"
    assert "CONDITION_CONTRADICTS_LINE" not in _audit(ws_code="RM61-01 Black Ceramic", reference="RM61-01",
                                                      source_text=line, year=2015, price=1670000,
                                                      currency="HKD", condition="Used")
    # a bare "new2023" still contradicts a Used offer
    assert "CONDITION_CONTRADICTS_LINE" in _audit(ws_code="RM61-01 Black Ceramic", reference="RM61-01",
                                                  source_text="new2023 rm61-01 1670000hkd", year=2023,
                                                  price=1670000, currency="HKD", condition="Used")


def test_audit_a_reference_starting_with_w_digit_is_no_month():
    assert written_months("W4PN0018") == set()
    assert written_months("W4 new") == {4}


def test_an_unknown_block_below_one_known_block():
    # the mirror case: the known watch took the year and the condition of the block below
    rows = _rows(f"4 {BLUE}\n5 {UNKNOWN}")
    assert rows == [("", "2012", "61,100 HKD"), ("116400GV Blue", "10/21", "117,100 HKD")]


def test_two_unknown_blocks_above_one_known_block():
    rows = _rows(f"3 {UNKNOWN}\n4 888888 Green Oys\nNEW 2020\nHKD 70,000\n5 {BLUE}")
    assert rows == [("", "2012", "61,100 HKD"), ("", "2020", "70,000 HKD"), ("116400GV Blue", "10/21", "117,100 HKD")]


def test_a_trailing_line_stays_with_the_last_block():
    rows = _rows(f"3 {UNKNOWN}\n4 {BLUE}\nDM for pics")
    assert rows == [("", "2012", "61,100 HKD"), ("116400GV Blue", "10/21", "117,100 HKD")]


def test_audit_a_usdt_price_is_no_watch_line():
    # Dec 20: '500Ku' (500k USDT) was read as a reference, so the 5980's own year line counted as another watch's
    from app.services.parser_audit import watch_tokens
    assert watch_tokens("2022, pre-owned 500Ku") == []
    assert watch_tokens("nos 1.05musdt") == []
    assert _audit(ws_code="5980/1400G", reference="5980/1400G", source_text="Patek Philippe 5980/1400G\n2022, pre-owned 500Ku",
                  year=2022, price=500000, currency="USD") == []


@pytest.mark.parametrize("marker", ["6⃣ ", "6️⃣ ", "6. ", "6) ", "12. "])
def test_a_numbered_list_line_keeps_its_own_reference_and_year(marker):
    # Dec 21: '6⃣ 126500 White 2024' had no reference: the line was dropped or took the year of the line above
    first = marker.replace("6", "5").replace("12", "11")
    rows = _rows(f"{first}126610LN 2017 Used Full set HKD 120k\n{marker}126500 White 2024 Used No Box HKD 250k")
    assert ("126610LN", "2017", "120,000 HKD") in rows
    assert any(r[1] == "2024" and r[2] == "250,000 HKD" for r in rows), rows


def test_a_list_number_is_not_stripped_before_a_price_or_a_count():
    assert svc._extract_ref_from_line("5.5k 126500") is None
    assert svc._extract_ref_from_line("2 pcs 126500") is None
    assert svc._extract_ref_from_line("12. 126500") == "126500"


def test_the_email_shows_the_lines_around_a_finding():
    from app.services.parser_audit import email_lines
    ex = {"ws_code": "126500LN White", "dealer": "+852", "line": "6⃣ 126500 White 2024", "why": "x", "stale": False,
          "context": "1⃣ 116500LN 2019\n5⃣ 126610LV 2017\n6⃣ 126500 White 2024\n7⃣ 5711/1A 2021"}
    out = email_lines({"checked": 1, "hours": 24, "counts": {"YEAR_NOT_IN_LINE": 1}, "total_findings": 1,
                       "examples": {"YEAR_NOT_IN_LINE": [ex]}})
    assert "        › 5⃣ 126610LV 2017" in out and "        › 7⃣ 5711/1A 2021" in out
