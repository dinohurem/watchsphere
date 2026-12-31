"""Parser audit of 31 Dec 2026: a watch line that starts with a brand was taken for a brand header when its
reference stood behind 'New'/'Used' ('JLC New Q1362510 - 2023'). A header is no watch line:
in a list the offer was lost, in a block the next watch got its year, condition and remarks."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc

HK = "+852 5555 0100"


def _w(ws_code, brand, reference, dial="", aliases=()):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference, "dial": dial,
                       "bracelet": "", "aliases": list(aliases), "oem_references": [], "list_prices": {},
                       "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("5269R", "Patek Philippe", "5269R"),
    _w("7175R", "Patek Philippe", "7175R"),
    _w("310.32.42.50.02.001", "Omega", "310.32.42.50.02.001"),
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
    txt = f"[31.12.26, 07:00:00] {HK}: {text}\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    return {r.get("WS-Code"): (r.get("Monat/Jahr"), r.get("Preis"), r.get("Zustand"), r.get("Bemerkungen"))
            for rows in out.values() for r in rows}


# --- the audit's texts --------------------------------------------------------------------------- #

def test_the_year_of_an_unknown_watch_with_its_price_below_stays_with_it():
    rows = _rows("🧰*JLC New Q1362510 - 2023 Full set*\n$110,000 HKD\n"
                 "🧰*New  310.32.42.50.02.001 Fresh date full set* $100,000 HKD")
    assert rows["310.32.42.50.02.001"] == ("", "100,000 HKD", "Unworn", "fullset")


def test_a_reference_behind_new_is_not_lost_from_a_list():
    rows = _rows("7175R 2015 new 125,000 usdt\nPP New 5269R full set 500,000 HKD\nNew 310.32.42.50.02.001 100,000 HKD")
    assert rows["7175R"][:2] == ("2015", "125,000 USD")
    assert rows["5269R"] == ("", "500,000 HKD", "Unworn", "fullset")


# --- header or watch line -------------------------------------------------------------------------- #

@pytest.mark.parametrize("line", [
    "🧰*JLC New Q1362510 - 2023 Full set*", "PP New 5269R full set 500,000 HKD", "Rolex used 126500 2024 250k hkd",
])
def test_a_brand_with_a_reference_is_no_header(line):
    assert svc.detect_brand_header(line) is None


@pytest.mark.parametrize("line,brand", [
    ("Ap Used ✨✨", "Audemars Piguet"), ("RM Used Fullset✨✨", "Richard Mille"),
    ("PP stock🍰🍰", "Patek Philippe"), ("Rolex New 2026", "Rolex"), ("Rolex stock list 31/12/2026", "Rolex"),
    ("Rolex stock 20261231", "Rolex"), ("Patek new stock +85255550100", "Patek Philippe"),
    ("RM New WOMEN Box x 15", "Richard Mille"), ("Rolex Used 100pcs", "Rolex"), ("⚠Rolex 36mm⚠", "Rolex"),
    ("AP NEW from 250000 hkd", "Audemars Piguet"),
    ("Rolex new from 950000usdt", "Rolex"),
])
def test_headers_stay_headers(line, brand):
    assert svc.detect_brand_header(line) == brand
