"""Parser audit of 2 Jan 2027, RM67-02 Italy: a Richard Mille list whose lines leave out 'RM' ('58-01 2022 used 2.8m
hkd'). Those lines were no watch lines, so their prices became offers of the one RM written in full.

The lines are those of the audit email (the 58-01 line is quoted in the finding)."""
import json
from datetime import datetime

import pytest

from app.services import wtb_wts_service as svc


def _w(ws_code, brand, reference, dial=""):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference, "dial": dial,
                       "bracelet": "", "aliases": [], "oem_references": [], "list_prices": {}, "status": "active",
                       "cover_image": ""})


CATALOG = "\n".join([_w("RM67-02 Italy", "Richard Mille", "RM67-02", "Italy"),
                     _w("RM67-02 Alexis Pinturault", "Richard Mille", "RM67-02", "Alexis"),
                     _w("RM58-01", "Richard Mille", "RM58-01")])


@pytest.fixture(scope="module")
def index():
    import asyncio
    return asyncio.run(svc.build_watch_index(CATALOG))


def _matched(index, text):
    when = datetime(2027, 1, 2, 5)
    out = svc._process_messages_sync([{"timestamp": when, "sender": "+852 5555 0100", "content": text,
                                       "attachments": []}], "WTS", index, "Test group", 1, 2027, None, None)
    return sorted((r["WS-Code"], r.get("Monat/Jahr"), r.get("Preis")) for r in out["matched_rows"])


LIST = ("→ 58-01 2022 used 2.8m hkd\n→ 67-02 Alexis n11/2026 529k usdt\n→ 67-02 Alexis n10/2026 528k usdt\n"
        "→ 67-02 Italy n12/2026 412k usdt\n→ RM67-02 Italy 🇮🇹\n12/2026 - HKD3,450,000")


def test_a_list_without_rm_keeps_every_price_at_its_own_watch(index):
    rows = _matched(index, LIST)
    assert [r for r in rows if r[0] == "RM67-02 Italy"] == [
        ("RM67-02 Italy", "12/26", "3,450,000 HKD"), ("RM67-02 Italy", "12/26", "412,000 USD")]
    assert ("RM58-01", "2022", "2,800,000 HKD") in rows


def test_a_bare_reference_below_the_named_watch(index):
    assert _matched(index, "→ RM67-02 Italy 🇮🇹\n12/2026 - HKD3,450,000\n→ 58-01 2022 used 2.8m hkd") == [
        ("RM58-01", "2022", "2,800,000 HKD"), ("RM67-02 Italy", "12/26", "3,450,000 HKD")]


@pytest.mark.parametrize("text", [
    "RM67-02 Italy\n10-24 full set 412k usdt",        # a card date
    "RM67-02 Italy\n11-03 full set 412k usdt",        # a date in the shape of an RM reference, no name behind it
    "RM67-02 Italy\n12-05 arrive 412k usdt",          # a day
    "RM67-02 Italy\n58-01 strap also available",      # no price
    "126610LN 2022 hkd 90k\n58-01 grey 2022 2.8m hkd",  # nothing names Richard Mille
    "RM67-02 Italy\nused RM58-01 2022 2.8m hkd",      # already written in full
])
def test_other_lines_are_not_touched(text):
    assert svc._name_bare_rm_references(text) == text
