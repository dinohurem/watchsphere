"""Parser audit of 30 Dec 2026: 'second-hand' is used, a condition word glued to the amount, an empty 'Used:'
heading below the watch, the AI check putting the list price back, and years inside dotted references (audit)."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc
from app.services.parser_audit import audit_order

HK = "+852 5555 0100"


def _w(ws_code, brand, reference, dial="", aliases=()):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference, "dial": dial,
                       "bracelet": "", "aliases": list(aliases), "oem_references": [], "list_prices": {},
                       "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("5269R", "Patek Philippe", "5269R"),
    _w("7175R", "Patek Philippe", "7175R"),
    _w("PAM01539", "Panerai", "PAM01539"),
    _w("RM27-05 White", "Richard Mille", "RM27-05", "White", ["RM 27-05 White"]),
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
    txt = f"[30.12.26, 10:00:00] {HK}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    return sorted((r.get("WS-Code") or "", r.get("Monat/Jahr"), r.get("Preis"), r.get("Zustand"))
                  for rows in out.values() for r in rows)


def _audit(**order):
    return [f["code"] for f in audit_order({"_id": "x", "order_type": "sell", "currency": "HKD", **order})]


# --- second-hand ------------------------------------------------------------------------------- #

@pytest.mark.parametrize("word", ["(second-hand)", " second hand", " secondhand", " 2nd hand"])
def test_second_hand_is_used(word):
    assert _rows(f"PP5269r\n2026y N12{word}\n508,000HKD🇭🇰") == [("5269R", "12/26", "508,000 HKD", "Used")]


@pytest.mark.parametrize("line", ["5269R N12 blue second hand 508,000HKD", "5269R N12 central second hand 508,000HKD"])
def test_the_seconds_hand_of_the_dial_is_no_condition(line):
    assert svc.wts_condition(line) == "Unworn"


def test_second_hand_as_a_section_header():
    assert svc._detect_section_condition("Second-hand") == "Used"


# --- a condition word glued to the amount -------------------------------------------------------- #

@pytest.mark.parametrize("glued,condition", [("new125000 usdt", "Unworn"), ("used125000usdt", "Used"),
                                             ("new125k usdt", "Unworn")])
def test_a_condition_glued_to_the_amount_keeps_the_watches_apart(glued, condition):
    assert _rows(f"7175r 2015 {glued}\nRm\nRM 27-05 White 4.0m usdt") == [
        ("7175R", "2015", "125,000 USD", condition), ("RM27-05 White", "", "4,000,000 USD", "")]


@pytest.mark.parametrize("text", ["5269R new2024 508,000HKD", "5269R new10 508,000HKD", "new126500LN 200k hkd",
                                  "new2024 usdt 65000"])
def test_years_months_and_references_behind_new_stay_glued(text):
    assert svc._normalize_price_text(text) == text


# --- an empty heading below the watch ------------------------------------------------------------ #

PAM = "pam01539 64800 n12 -38\nPp:\nUsed:\nWelcome to offer\nhttps://chat.whatsapp.com/Abc5moZGwfj5Ry3yD7tmYE?mode=gi_t"


def test_an_empty_heading_below_the_watch_is_not_its_condition():
    assert _rows(PAM) == [("PAM01539", "12/26", "40,176 HKD", "Unworn")]
    order = dict(ws_code="PAM01539", reference="PAM01539", source_text=PAM, year=2026, watch_month=12, price=40176)
    assert "CONDITION_CONTRADICTS_LINE" not in _audit(condition="Unworn", **order)


def test_a_heading_between_the_watch_and_its_price_still_counts():
    text = "PP5269r\nUsed:\n508,000HKD"
    assert _rows(text)[0][3] == "Used"
    order = dict(ws_code="5269R", reference="5269R", source_text=text, price=508000)
    assert "CONDITION_CONTRADICTS_LINE" in _audit(condition="Unworn", **order)


def test_a_condition_line_without_colon_below_the_watch_still_counts():
    assert _rows("PP5269r 508,000HKD\nUsed")[0][3] == "Used"


# --- the AI check and a calculated discount price ------------------------------------------------- #

def _ai(monkeypatch, price):
    async def verify(items, *a, **k):
        return [{"index": i["index"], "action": "flip", "confidence": 99, "ws_code": i["current_ws_code"],
                 "price": price, "currency": "HKD", "reason": "price"} for i in items]
    monkeypatch.setattr(svc, "batch_ai_verify", verify)
    from app.core.config import settings
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-only", raising=False)  # the AI step runs, with the stub


def test_the_ai_check_does_not_put_the_list_price_back(monkeypatch):
    _ai(monkeypatch, "64,800")
    assert _rows("pam01539 64800 n12 -38") == [("PAM01539", "12/26", "40,176 HKD", "Unworn")]


def test_the_ai_check_still_corrects_another_price(monkeypatch):
    _ai(monkeypatch, "41,000")
    assert _rows("pam01539 64800 n12 -38 net 41,000 hkd")[0][2] == "41,000 HKD"


# --- audit: a year inside a dotted reference ------------------------------------------------------ #

@pytest.mark.parametrize("line,ref", [("485.se.2010.rw.1204 $109700 -31%", "485.SE.2010.RW.1204"),
                                      ("🎆 581.NE.2010.RW.1204 74K HKD -31%", "581.NE.2010.RW.1204")])
def test_audit_the_digits_of_a_dotted_reference_are_no_year(line, ref):
    assert "YEAR_MISSING" not in _audit(ws_code=ref, reference=ref, source_text=line, price=75693)
    # a real year behind the reference is still demanded
    assert "YEAR_MISSING" in _audit(ws_code=ref, reference=ref, source_text=line + " 2021", price=75693)
