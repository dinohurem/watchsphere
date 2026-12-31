"""Parser audit of 31 Dec 2026: 'RM 27-05 White 4.0m usdt' (with a space) was taken for a brand header. In a list the
offer was lost, in a block it took the year, condition and remarks of another watch."""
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
    _w("RM27-05 White", "Richard Mille", "RM27-05", "White", ["RM 27-05 White"]),
    _w("RM52-01 Skull", "Richard Mille", "RM52-01", "Skull", ["RM 52-01 Skull"]),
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

RM_LINES = ("RM 27-05 White 4.0m usdt\n"
            "RM 52-01 Pirate Captain Collaboration  One-Eyed Pink Skull  Limited to 1 piece 2.1M usdt\n"
            "Rm023ti drill 2020 full set 101000usdt")


def test_a_spaced_rm_reference_is_a_watch_line_behind_a_block():
    rows = _rows(f"5269R\n508,000 HKD\nRm\n{RM_LINES}")
    assert rows["5269R"][1] == "508,000 HKD"
    assert rows["RM27-05 White"] == ("", "4,000,000 USD", "", "USDT")


def test_a_spaced_rm_reference_is_not_lost_from_a_list():
    rows = _rows(f"7175r 2015 new125000 usdt\nRm\n{RM_LINES}")
    assert rows["7175R"][:2] == ("2015", "125,000 USD")
    assert rows["RM27-05 White"] == ("", "4,000,000 USD", "", "USDT")


@pytest.mark.parametrize("line", ["RM 27-05 White 4.0m usdt", "→ RM 50-03 Malcolm used 2018 950000usdt", "Rm 65-01 Rose Gold"])
def test_a_spaced_rm_reference_is_no_header(line):
    assert svc.detect_brand_header(line) is None


@pytest.mark.parametrize("line", ["RM Used Fullset✨✨", "RM stock🍰🍰", "RM New WOMEN Box x 15"])
def test_rm_headers_stay_headers(line):
    assert svc.detect_brand_header(line) == "Richard Mille"
