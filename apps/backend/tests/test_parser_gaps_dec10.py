"""Parser gaps left over after the import replay: hyphenated sibling references, a bare amount in a USDT message,
and a year on its own line of a single-watch message."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc

HK = "+852 6547 2648"


def _w(ws_code, brand, reference, model="", **kw):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": model, "reference": reference,
                       "dial": "", "bracelet": "", "aliases": [], "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": "", **kw})


CATALOG = "\n".join([
    _w("81005-11-3407-1CM", "Girard-Perregaux", "81005-11-3407-1CM", "Laureato"),
    _w("5712G", "Patek Philippe", "5712G", "Nautilus"),
    _w("RM21-01", "Richard Mille", "RM21-01", "Tourbillon"),
    _w("126233 White Rom Jub", "Rolex", "126233", "Datejust 36"),
    _w("116515LN Sundust", "Rolex", "116515LN", "Daytona"),
    _w("134303", "Hublot", "134303", "Classic Fusion"),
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


def _gen(text, mode="WTS", sender=HK):
    txt = "".join(f"[08.12.26, 10:00:{i:02d}] {sender}: {m}\n" for i, m in enumerate(text.split("\n---\n")))
    return asyncio.run(svc.process_generation(txt_content=txt, mode=mode, ref_month=12, ref_year=2026,
                                              group_name="Test group", jsonl_content=CATALOG))["rows"]


def _all(rows):
    return [(b, r) for b, rs in rows.items() for r in rs]


@pytest.mark.parametrize("text", ["GIRARD-PERREGAUX\n81005-32-3080-1CX", "81005-32-3080-1CX", "GP\n81005-32-3080-1CX 2024 hkd",
                                  "Girard Perregaux 81005-32-3080-1CX 2024\n---\n5712G 91000usdt"])
def test_hyphenated_reference_with_other_suffix_is_no_sibling_match_and_no_price(text):
    rows = _gen(text)
    for b, r in _all(rows):
        assert r.get("WS-Code") != "81005-11-3407-1CM", (b, r)
        assert "81,005" not in (r.get("Preis") or ""), (b, r)


def test_bare_k_amount_inherits_the_usdt_of_the_other_lines():
    text = "RM21-01 2021 86.5k\n5712G 2022yr 91000usdt\n116515LN 2020 70k usdt"
    rows = _gen(text)
    hit = [(b, r) for b, r in _all(rows) if "86.5k" in (r.get("Original Text") or "")]
    assert hit and hit[0][0] == "matched" and hit[0][1]["Preis"] == "86,500 USD", hit


def test_bare_amount_stays_in_the_sender_currency_when_the_message_mixes_currencies():
    rows = _gen("RM21-01 2021 86.5k\n5712G 2022yr 91000usdt\n116515LN 2020 HKD 70k")
    hit = [(b, r) for b, r in _all(rows) if "86.5k" in (r.get("Original Text") or "")]
    assert hit and hit[0][1]["Preis"] == "86,500 HKD", hit


def test_guard_does_not_guess_another_currency_for_a_bare_amount_in_a_usdt_message():
    from app.services.ws_quality import guard
    cat = {"reference": "RM21-01", "oem_references": [], "aliases": [], "dial": "", "bracelet": ""}
    msg = "RM21-01 2021 86.5k\n5712G 2022yr 91000usdt\n116515LN 2020 70k usdt"
    v = guard.check_offer(side="WTS", ws_code="RM21-01", price=86500, currency="USD", source_line="RM21-01 2021 86.5k",
                          catalog=cat, reference_price_usd=11000, reference_count=9, message=msg)
    assert "currency" not in v.suggestion and not any(r.startswith("price_fits_only_as") for r in v.reasons), v


def test_year_on_separate_line_of_single_watch_message_is_taken():
    rows = _gen("48,000 AED \U0001F1E6\U0001F1EA\n13,115 USD \U0001F1FA\U0001F1F8\nFor box 1500 AED +\n134303\n"
                "100years anniversary\nBrand new 2026 \U0001F3F7")
    allr = _all(rows)
    assert len(allr) == 1
    b, r = allr[0]
    assert (b, r["Preis"], r["Monat/Jahr"]) == ("matched", "48,000 AED", "2026"), allr


def test_a_quantity_of_years_is_no_reference_of_another_watch():
    assert not svc._has_foreign_ref_token("100years anniversary")
    assert svc._has_foreign_ref_token("Q9068671 fullset 2023y")
