"""Second random sample of 12 Dec 2026, and the Atlas query-targeting alert of the same day.

A year or condition on the watch's own line beats the lines around it; the polled pipeline status and the expired-file
cleanup have indexes. Every line below is written by hand, none is a production row."""
import asyncio
import json

import pytest

from app.models.pipeline import PipelineUpload
from app.models.whatsapp_import import WhatsAppImport
from app.models.wtb_wts import WtbWtsRun
from app.services import wtb_wts_service as svc

HK = "+852 5555 0100"


def _w(ws_code, brand, reference):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference,
                       "dial": "", "bracelet": "", "aliases": [], "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("26331ST Blue", "Audemars Piguet", "26331ST.OO.1220ST.01"),
    _w("RM011", "Richard Mille", "RM011"),
    _w("126610LN", "Rolex", "126610LN"),
    _w("5212A", "Patek Philippe", "5212A"),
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


def _row(text, ws_code):
    txt = f"[08.12.26, 10:00:00] {HK}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    rows = [r for rows in out.values() for r in rows if r.get("WS-Code") == ws_code]
    assert len(rows) == 1, out
    return rows[0]


# --- the watch's own line wins ---------------------------------------------------------------------------

def test_year_on_the_own_line_beats_a_year_line_above():
    row = _row("2018y\n26331st blue $310,000, 2023y", "26331ST Blue")
    assert row["Monat/Jahr"] == "2023"


def test_condition_on_the_own_line_beats_new_of_the_watch_above():
    row = _row("🔥 Prototype Tourbillon X - New (Open) - $520,000\n🔥 RM011 RG Richard Mille - Mint 04/2016 - $150,000",
               "RM011")
    assert row["Zustand"] == "Used"
    assert row["Monat/Jahr"] == "04/16"
    assert row["Preis"] == "150,000 HKD"


def test_mint_under_a_new_header_is_used():
    text = "ALL NEW STOCK\n🍀 126610LN - 11/2026 - New HKD 108,000\n🔥 RM011 Richard Mille - Mint 04/2016 - $150,000"
    assert _row(text, "RM011")["Zustand"] == "Used"
    assert _row(text, "126610LN")["Zustand"] == "Unworn"


@pytest.mark.parametrize("line,cond", [
    ("RM011 Richard Mille - Mint 04/2016 - $150,000", "Used"),
    ("26331ST 2024 MINT CONDITION FULL SET 75.000", "Used"),
    ("126334 mint green jub N12", "Unworn"),          # a dial colour, the N-month says new
    ("126234 mint jub W11 hkd 99000", None),          # a dial colour: no condition written
])
def test_mint_is_a_used_grade_only_in_condition_position(line, cond):
    assert svc.wts_condition(line, None, 2026) == cond


@pytest.mark.parametrize("text,ws,year,cond", [
    ("126610LN\n2025 - Like New\n47,500 AED", "126610LN", "2025", "Used"),     # nothing on the own line
    ("New 2026\n126610LN black\nhkd 108000", "126610LN", "2026", "Unworn"),    # header applies
    ("5212A\nUsed 2021\nfull set hkd 260000", "5212A", "2021", "Used"),
])
def test_scope_fields_still_apply_when_the_own_line_says_nothing(text, ws, year, cond):
    row = _row(text, ws)
    assert (row["Monat/Jahr"], row["Zustand"]) == (year, cond)


def test_own_watch_line_needs_exactly_one_line():
    w = {"ws_code": "126610LN", "reference": "126610LN"}
    assert svc._own_watch_line("126610LN black\nhkd 108000", w) == "126610LN black"
    assert svc._own_watch_line("126610LN black\n126610LN again", w) is None
    assert svc._own_watch_line("no reference here\nhkd 108000", w) is None
    assert svc._own_watch_line("126610LN", None) is None


# --- indexes behind the query-targeting alert -------------------------------------------------------------

def _declared(model):
    out = []
    for ix in model.Settings.indexes:
        keys = getattr(ix, "document", {}).get("key") if hasattr(ix, "document") else ix
        out.append(list(keys.items()) if isinstance(keys, dict) else ([(keys, 1)] if isinstance(keys, str) else keys))
    return out


def test_pipeline_status_queries_have_indexes():
    declared = _declared(PipelineUpload)
    assert [("status", 1), ("processed_at", -1)] in declared
    assert [("status", 1), ("processed_to", -1)] in declared


@pytest.mark.parametrize("model", [WtbWtsRun, WhatsAppImport])
def test_expired_file_cleanup_has_an_index(model):
    assert [("files_expire_at", 1)] in _declared(model)


def test_a_condition_line_of_the_same_watch_is_not_overruled():
    # "Condition: Like New" has no price and no reference: it is this watch's condition line
    row = _row("Rolex 126610LN (New box, 2024)\nPrice EUR 9800\nCondition: Like New", "126610LN")
    assert row["Zustand"] == "Used"


def test_a_condition_of_another_watch_line_is_overruled():
    row = _row("Used RM11-03 grey 2019 210k usdt\nNew 5212A white N12 HKD 300000", "5212A")
    assert (row["Zustand"], row["Monat/Jahr"]) == ("Unworn", "12/26")
