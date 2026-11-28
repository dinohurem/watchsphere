"""References first, prices after (Kenan, 28 Nov 2026): N reference lines, then N price lines -> matched in
order; shared lines ('New 2026') apply to all. A different number of references and prices -> review."""
import asyncio
from pathlib import Path

import pytest

from app.services import wtb_wts_service as svc

HERE = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def rows():
    async def none(*a, **k):
        return []

    async def no_peers(ws_codes, rates):
        return {}

    mp = pytest.MonkeyPatch()
    mp.setattr(svc, "batch_ai_match", none)
    mp.setattr(svc, "batch_ai_verify", none)
    mp.setattr(svc, "_load_app_peers", no_peers)
    try:
        res = asyncio.run(svc.process_generation(
            txt_content=(HERE / "generator_refs_then_prices.txt").read_text(), mode="WTS", ref_month=11,
            ref_year=2026, group_name="Test",
            jsonl_content=(HERE / "generator_refs_then_prices_catalog.jsonl").read_text()))
    finally:
        mp.undo()
    return [{**r, "_bucket": b} for b, rs in res["rows"].items() for r in rs]


def test_same_count_matched_in_order(rows):
    got = sorted((r["WS-Code"], r["Preis"], r["Monat/Jahr"], r["Zustand"]) for r in rows
                 if r["_bucket"] == "matched" and r["Nummer"].endswith("209"))
    assert got == [("15551ST Grey", "205,000 AED", "2026", "Unworn"),
                   ("15551ST Ice Blue", "255,000 AED", "2026", "Unworn")]
    assert not [r for r in rows if r["Nummer"].endswith("209") and r["_bucket"] != "matched"]


def test_different_count_goes_to_review_without_a_price(rows):
    mine = [r for r in rows if r["Nummer"].endswith("210")]
    assert sorted(r["WS-Code"] for r in mine) == ["15551ST Blue", "15551ST Grey", "15551ST Ice Blue"]
    for r in mine:
        assert r["_bucket"] == "needs_review"
        assert not r.get("Preis")
        assert "different number of prices" in r["Review Reason"]
