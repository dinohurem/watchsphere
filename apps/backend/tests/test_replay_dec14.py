"""Regressions found by the Dec 14 replay of stored offers: a case size is no price, and a retail-price line is no
unknown watch's reference line. Every line below is written by hand, none is a production row."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc

HK = "+852 5555 0100"


def _w(ws_code, brand, reference):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference,
                       "dial": "", "bracelet": "", "aliases": [], "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([_w("15510ST", "Audemars Piguet", "15510ST.OO.1320ST.06"), _w("5212A", "Patek Philippe", "5212A")])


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
    return [(b, r.get("WS-Code"), r.get("Monat/Jahr"), r.get("Zustand"), r.get("Preis")) for b, rows in out.items()
            for r in rows]


@pytest.mark.parametrize("size", ["40MM", "40mm", "40 mm"])
def test_a_case_size_on_the_watch_line_is_no_price(size):
    assert _rows(f"Maker 15510ST {size}\n2026 brand new FRESH 150K USD") == [
        ("matched", "15510ST", "2026", "Unworn", "150,000 USD")]


@pytest.mark.parametrize("retail", ["HKretail 210100", "HK retail 210100", "RRP 210100"])
def test_a_retail_price_line_is_no_reference_line(retail):
    assert _rows(f"🌻5212A\n{retail}\n40%HKD126060") == [("matched", "5212A", "", "", "126,060 HKD")]
