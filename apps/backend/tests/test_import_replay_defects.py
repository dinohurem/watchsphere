"""Defects found by replaying the real imports of 8-9 Dec 2026 through the parser and checking the rows line by
line (PR fix/import-replay-verification). Every line is a real dealer line (phone numbers anonymised)."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc
from app.services.ws_quality import dates as dates_mod
from app.services.ws_quality.discount import find_discount
from app.services.ws_quality.wtb import parse_wtb_line


def _w(ws_code, brand, reference, model="", aliases=(), **kw):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": model, "reference": reference,
                       "dial": "", "bracelet": "", "aliases": list(aliases), "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": "", **kw})


CATALOG = "\n".join([
    _w("5723/1R Brown", "Patek Philippe", "5723/1R", "Nautilus", ["choco"]),
    _w("279381g Choco Jub", "Rolex", "279381g", "Pearlmaster", ["279381g choco"]),
    _w("279381g Green Jub", "Rolex", "279381g", "Pearlmaster"),
    _w("116515LN Sundust", "Rolex", "116515LN", "Daytona", ["pink"]),
    _w("126234VI Pink Jub", "Rolex", "126234VI", "Datejust 36", ["126234 vixi pink jub"]),
    _w("WHTA0032", "Cartier", "WHTA0032", "Tank"),
    _w("5712G", "Patek Philippe", "5712G", "Nautilus"),
    _w("228398TBR", "Rolex", "228398TBR", "Day-Date 40"),
    _w("7128/1G", "Patek Philippe", "7128/1G", "Calatrava"),
    _w("RM21-01", "Richard Mille", "RM21-01", "Tourbillon"),
    _w("81010-11-3310-1GM", "Girard-Perregaux", "81010-11-3310-1GM", "Laureato"),
    _w("5130/1R", "Patek Philippe", "5130/1R", "World Time"),
    _w("126233 White Rom Jub", "Rolex", "126233", "Datejust 36"),
])
HK = "+852 6547 2648"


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
    r = asyncio.run(svc.process_generation(txt_content=txt, mode=mode, ref_month=12, ref_year=2026,
                                           group_name="Test group", jsonl_content=CATALOG))
    return r["rows"]


def _row(rows, bucket, needle):
    hit = [r for r in rows[bucket] if needle in (r.get("Original Text") or "")]
    assert hit, f"{needle!r} not in {bucket}: {[r.get('Original Text') for r in rows[bucket]]}"
    return hit[0]


# --- currency written glued to the amount ------------------------------------------------------------

@pytest.mark.parametrize("text,bare", [
    ("Rm07-01 Coloured Ceramics Fresh Date 2026 $728,000.00USDT", False),
    ("RM07-01 Blush Pink N11/26Year $728,000USDT", False),
    ("RM07-01 Black Ceramic 11/2026 $325k usdt", False),
    ("278273g choco oys $141000 n9/26", True),
])
def test_dollar_with_currency_word_glued_to_the_digits_is_not_bare(text, bare):
    assert svc.bare_dollar(text) is bare


# --- a post date is no card date ---------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "02/ 12 / 2026\n7128/1G HKD960k", "02/12/2026\n7128/1G HKD960k", "02.12.2026 7128/1G HKD960k",
])
def test_post_date_header_is_not_the_watch_date(text):
    d = dates_mod.read_date(text, 12, 2026)
    assert d.month is None and d.year is None


def test_line_date_wins_over_the_post_date_header():
    d = dates_mod.read_date("\U0001F506 02/ 12 / 2026\n\U0001F947Brand New\n7128/1G 11/2026 HKD960k", 12, 2026)
    assert (d.month, d.year) == (11, 2026)


@pytest.mark.parametrize("text,month,year", [
    ("7300/1200r white - 11/2026 - HKD 340,000", 11, 2026),
    ("15210or blue - 01/2023 - HKD 165,000", 1, 2023),
    ("126508G - 10.2026 - Oyster - HK$478,850", 10, 2026),
    ("new ap 26240st green 26n11 482.6k hkd", 11, 2026),       # a two-digit year glued in front of the N-month
])
def test_month_year_between_dashes_is_read(text, month, year):
    d = dates_mod.read_date(text.lower(), 12, 2026)
    assert (d.month, d.year) == (month, year)


def test_generator_patek_header_date_does_not_replace_the_line_month():
    rows = _gen("\U0001F506 02/ 12 / 2026\U0001F506\nPatek Philippe\nBrand New\n7128/1G 11/2026 HKD960k")
    r = _row(rows, "matched", "7128/1G")
    assert r["Monat/Jahr"] == "11/26" and r["Preis"] == "960,000 HKD"


# --- reference digits are no discount ----------------------------------------------------------------

@pytest.mark.parametrize("line", ["81010-11-3310-1GM|90k HKD", "81020-11-3370-1GM|-|HKD 95,000",
                                  "81015-52-002-52A - HKD 320k"])
def test_reference_with_hyphen_digits_is_not_a_price_minus_a_discount(line):
    assert find_discount(line) is None


def test_generator_girard_perregaux_keeps_the_dealer_price():
    rows = _gen("\U0001F48EGIRARD-PERREGAUX\n81010-11-3310-1GM|90k HKD")
    assert _row(rows, "matched", "81010-11-3310-1GM")["Preis"] == "90,000 HKD"


# --- a dial word never overrules the reference written on the line ----------------------------------

def test_dial_word_alias_does_not_pick_another_brand_for_an_unlisted_reference():
    rows = _gen("279381g17 Choco Jub N10 $189,000")
    r = _row(rows, "matched", "279381g17")
    assert r["WS-Code"] == "279381g Choco Jub"


def test_pink_alias_does_not_replace_the_written_reference():
    rows = _gen("278384VI pink N4 $161k")
    assert not [r for b in rows.values() for r in b if r.get("WS-Code") == "116515LN Sundust"]


# --- lines of other watches never leak into a listing ------------------------------------------------

def test_complete_listing_without_reference_is_not_the_header_of_the_next_watch():
    rows = _gen("\U0001F96F.P.Journe Octa sport Titanium black dial  12/2021 like new  1.1m hkd\n"
                "\U0001F96FWHTA0032 10/2026 new 170000u\n5712G 2022yr 91000usdt")
    r = _row(rows, "matched", "WHTA0032")
    assert (r["Preis"], r["Monat/Jahr"], r["Zustand"]) == ("170,000 USD", "10/26", "Unworn")


def test_rolex_dial_code_line_is_another_watch_not_a_header():
    rows = _gen("Rolex :\n128348-0037 2020 109000usdt\n228398tbr-0036 2023yr 830000hkd\n5712G 2022yr 91000usdt")
    r = _row(rows, "matched", "228398tbr-0036")
    assert (r["Preis"], r["Monat/Jahr"]) == ("830,000 HKD", "2023")


def test_continuation_of_another_unknown_watch_does_not_give_its_month_to_the_next_one():
    rows = _gen("Used\nRM21-01, RG Carbon, 2021, Like New, USDT 805K\n\U0001F341 Jacob & Co CA100.40.AB.BA.ABALA\n"
                "N8/26, New, HKD 2.48M")
    allrows = [r for b in rows.values() for r in b if r.get("WS-Code") == "RM21-01"]
    assert len(allrows) == 1
    assert (allrows[0]["Preis"], allrows[0]["Monat/Jahr"]) == ("805,000 USD", "2021")


def test_section_header_between_two_watches_rules_the_watches_below_it():
    rows = _gen("NEW Rolex\n*228398TBR Pave - N1/2026*\n$605,000 HKD\nUSED Rolex\n*228398TBR Pave - 2022*\n$640,000 HKD\n"
                "*5712G - 2018*\n$500,000 HKD\n5130/1R hkd 1.2m N5")
    first = _row(rows, "matched", "N1/2026")
    assert first["Zustand"] == "Unworn"
    used = [r for r in rows["matched"] if "2022" in (r.get("Original Text") or "") and "640,000" in r["Preis"]]
    assert used and used[0]["Zustand"] == "Used"


# --- WTB -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "WTB 2 LINKS FOR 5130/1R\nAutomatically posted by Easychrono.com",
    "WTB: Patek Philippe Watch Strap 20x16 mm Alligator Dark Brown\nRef:D-E82\nFor Patek Philippe 5130/1R",
])
def test_wtb_for_a_part_is_not_a_wtb_for_the_watch(text):
    rows = _gen(text, mode="WTB")
    assert not rows["matched"] and not rows["needs_review"]


def test_colour_word_does_not_reject_the_only_catalog_entry_that_names_no_dial():
    cat = CATALOG + "\n" + _w("5980/60G", "Patek Philippe", "5980/60G", "Nautilus Chronograph")
    r = asyncio.run(svc.process_generation(
        txt_content=f"[08.12.26, 10:00:00] {HK}: \U0001F33B5980/60G-001 blue 2025y hkd 1.302m\n",
        mode="WTS", ref_month=12, ref_year=2026, group_name="Test group", jsonl_content=cat))["rows"]
    row = _row(r, "matched", "5980/60G-001")
    assert (row["WS-Code"], row["Preis"], row["Monat/Jahr"]) == ("5980/60G", "1,302,000 HKD", "2025")


def test_colour_after_the_year_still_picks_the_variant_when_the_reference_is_an_alias_of_one_variant():
    cat = CATALOG + "\n" + "\n".join([
        _w("5726/1A Blue", "Patek Philippe", "5726/1A", "Nautilus", ["5726/1A", "5726 1A"], dial="Blue"),
        _w("5726/1A Grey", "Patek Philippe", "5726/1A", "Nautilus", ["5726/1A Gray"], dial="Black Gradient"),
        _w("5726/1A White", "Patek Philippe", "5726/1A", "Nautilus", ["5726/1A Wht"], dial="White")])
    out = {}
    for text in ("\U0001F340" + "5726/1A 2016 grey full set HKD805k", "5726/1A 2013 white HKD900k", "5726/1A 2013 HKD800k"):
        r = asyncio.run(svc.process_generation(
            txt_content=f"[08.12.26, 10:00:00] {HK}: {text}\n", mode="WTS", ref_month=12, ref_year=2026,
            group_name="Test group", jsonl_content=cat))["rows"]
        out[text.split()[2] if "full" in text else text.split()[2]] = [x["WS-Code"] for b in r.values() for x in b]
    assert out["grey"] == ["5726/1A Grey"] and out["white"] == ["5726/1A White"] and out["HKD800k"] == ["5726/1A Blue"]


def test_spaced_post_date_header_is_no_reference():
    assert svc._extract_ref_from_line("\U0001F506 02/ 12 / 2026\U0001F506") is None
    rows = _gen("\U0001F506 02/ 12 / 2026\U0001F506\n\U0001F917 Inquiries are welcome\nPatek Philippe\n7128/1G 11/2026 HKD960k\n"
                "5712G 2022yr 91000usdt")
    assert not rows["not_in_database"] and not rows["needs_review"]


def test_stock_list_of_unknown_watches_is_one_row_per_line():
    rows = _gen("Used  Q9068671  fullset2023y  HKD 41,700\nUsed  Q3468121  fullset2014y  HKD 43,700\n"
                "Used  Q3448120  fullset2017y  HKD 45,400\nUsed  Q1362501  fullset2017y  HKD 81,600")
    got = sorted((r["Preis"], r["Monat/Jahr"]) for r in rows["not_in_database"])
    assert got == [("41,700 HKD", "2023"), ("43,700 HKD", "2014"), ("45,400 HKD", "2017"), ("81,600 HKD", "2017")]


def test_wtb_box_and_papers_any_is_no_full_set_requirement():
    w = parse_wtb_line("Looking for: Rolex 126233\nCondition: Prefer New\nBox & Papers: Any", "", "HK",
                       reference="126233")
    assert w["full_set_required"] is False
    w = parse_wtb_line("Looking for: Rolex 126233 Box & Papers", "", "HK", reference="126233")
    assert w["full_set_required"] is True
