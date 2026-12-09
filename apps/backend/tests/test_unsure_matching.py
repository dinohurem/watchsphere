"""Unsure root causes, part 3: lines the matcher put on a WRONG watch (the guard then held them) or on a family of
watches it should not have looked at. Real dealer lines (Dec 2026); the catalog is the minimum the cases need.

A wrong confident match is worse than Unsure: each case below must end as "not in database" (the dealer wrote
a reference the catalog does not have) or on the right watch, never on a neighbour.
"""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc


def _w(ws_code, reference, brand="Rolex", oem=(), aliases=(), dial=""):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "M", "reference": reference, "dial": dial,
                       "bracelet": "", "aliases": list(aliases), "oem_references": list(oem),
                       "list_prices": {}, "status": "active"})


CATALOG = "\n".join([
    # a bare colour word as alias (real catalog: 116515LN Sundust has the alias "pink")
    _w("116515LN Sundust", "116515LN", aliases=["116515LN Pink", "116515 Pink", "pink"], dial="Pink"),
    _w("26231ST Pink", "26231ST.ZZ.D069CA.01", "Audemars Piguet", oem=["26231ST.ZZ.D069CA.01"],
       aliases=["26231 ST Pink"], dial="Pink"),
    # the family has a variant whose reference is the plain "26231ST" (Green) and one with the long maker reference
    _w("26231ST Green", "26231ST", "Audemars Piguet", aliases=["26231 ST Green"], dial="Green"),
    _w("126000 Tiffany", "126000", aliases=["tiffany"], dial="Tiffany"),
    _w("126000 Black", "126000", dial="Black"),
    # Vacheron: -B / -H is the strap code, a different variant
    _w("1100S/000G-H175", "1100S/000G-H175", "Vacheron Constantin", oem=["1100S/000G-H175"]),
    _w("4520V/210A-B483", "4520V/210A-B483", "Vacheron Constantin", oem=["4520V/210A-B483"]),
    # Omega: the first block of a dotted reference is a family number shared by hundreds of watches
    _w("220.10.41.21.02.001", "220.10.41.21.02.001", "Omega"),
    _w("220.12.41.21.02.002", "220.12.41.21.02.002", "Omega"),
    _w("220.10.41.21.10.001", "220.10.41.21.10.001", "Omega"),
    # Blancpain: ws code is "<model> <variant>", dealers write model-variant-strap
    _w("5000 36S40", "5000 36S40", "Blancpain"),
    _w("5000 1110", "5000 1110", "Blancpain"),
    _w("5000 1210", "5000 1210", "Blancpain"),
    # Richard Mille: RM07-01 and RM007 are two different watches
    _w("RM007 RG", "RM007", "Richard Mille", aliases=["RM07 RG", "RM07 Rose Gold", "RM007"]),
    _w("RM07-01 Black Ceramic Black Lip", "RM07-01", "Richard Mille", aliases=["RM 07-01 Black Ceramic Black Lip"]),
    # a number that is also a catalog reference
    _w("79000", "79000", "Tudor"),
    _w("35500", "35500", "Tudor"),
    # descriptor written glued to the reference, or with a typo (all of these were sent to the AI, which got them right)
    _w("336934 Green Jub", "336934", dial="Green", aliases=["336934 Green Jubilee"]),
    _w("336934 Green Oys", "336934", dial="Green", aliases=["336934 Green Oyster"]),
    _w("336934 Blue Jub", "336934", dial="Blue", aliases=["336934 Blue Jubilee"]),
    _w("124200 Candy Pink", "124200", dial="Candy Pink", aliases=["124200 Candy"]),
    _w("124200 Blue", "124200", dial="Blue"),
    _w("124200 Silver", "124200", dial="Silver"),
    _w("126621 Choco", "126621", dial="Chocolate", aliases=["126621 Chocolate"]),
    _w("126621 Black", "126621", dial="Black"),
    _w("278274g Silver Jub", "278274", dial="Silver", aliases=["278274g Silver Jubilee"]),
    _w("278274g Blue Jub", "278274", dial="Blue", aliases=["278274g Blue Jubilee"]),
    _w("228238A Onyx", "228238A", dial="Onyx"),
    _w("228238A Champ", "228238A", dial="Champagne"),
    _w("126505 Blk", "126505", dial="Black"),
    _w("126505 White", "126505", dial="White"),
    _w("RM010 RG Full Diamond", "RM010", "Richard Mille"),
    _w("RM010 RG Medium Diamond", "RM010", "Richard Mille"),
    _w("RM010 TI", "RM010", "Richard Mille"),
    _w("5200 1110", "5200 1110", "Blancpain"),
    _w("5200 1210", "5200 1210", "Blancpain"),
    _w("AC02 12B40", "AC02 12B40", "Blancpain"),
    _w("AC02 1110", "AC02 1110", "Blancpain"),
    _w("15510OR Blue Full Gold", "15510OR", "Audemars Piguet", dial="Blue"),
    _w("15510OR Black Full Gold", "15510OR", "Audemars Piguet", dial="Black"),
    _w("15510OR Blue Leather", "15510OR", "Audemars Piguet", dial="Blue"),
    _w("26331OR Brown Full Gold", "26331OR", "Audemars Piguet", dial="Brown"),
    _w("26331OR Blue", "26331OR", "Audemars Piguet", dial="Blue"),
    _w("15500OR Black Full Gold", "15500OR", "Audemars Piguet", dial="Black"),
    _w("15500OR Black Leather", "15500OR", "Audemars Piguet", dial="Black"),
    _w("15551OR Blue", "15551OR", "Audemars Piguet", dial="Blue"),
    _w("15551OR Black", "15551OR", "Audemars Piguet", dial="Black"),
    _w("128348A Green Ombre", "128348RBR", aliases=["128348a Ombre Green"], dial="Green Ombre"),
    _w("128348A Champ", "128348RBR", dial="Champagne"),
    _w("128348RBR", "128348RBR"),
    _w("128345A Blue Green", "128345RBR", dial="Blue-green"),
    _w("128345A Grey", "128345RBR", dial="Grey"),
    _w("5396G Blue", "5396G", "Patek Philippe", dial="Blue"),
    _w("5396G White", "5396G", "Patek Philippe", dial="White", aliases=["5396G Wht"]),
    _w("511.NX.7071.RX", "511.NX.7071.RX", "Hublot"),
    _w("116598TBR Tiger Diamond Bracelet", "116598TBR", oem=["m116598TBR-0001", "116598TBR-0001"], dial="Tiger"),
    _w("116598TBR Tiger", "116598TBR", oem=["m116598TBR-0002", "116598TBR-0002"], dial="Tiger"),
])


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    async def none(*a, **k):
        return []

    async def no_peers(ws_codes, rates):
        return {}

    monkeypatch.setattr(svc, "batch_ai_match", none)
    monkeypatch.setattr(svc, "batch_ai_verify", none)
    monkeypatch.setattr(svc, "_load_app_peers", no_peers)


def run(text, month=12, year=2026, group="Test"):
    txt = f"[08.12.26, 12:38:00] +85200000003: {text}\n"
    res = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=month, ref_year=year,
                                             group_name=group, jsonl_content=CATALOG))
    out = []
    for bucket, rows in res["structured_rows"].items():
        for r in rows:
            out.append((bucket, r.get("WS-Code"), r))
    return out


def outcome(text):
    rows = run(text)
    assert rows, text
    return [(b, ws) for b, ws, _ in rows]


# --- a bare colour word is not a watch --------------------------------------------------------------------
def test_pink_alone_does_not_identify_the_sundust():
    """"26231ST 2018 Pink" went to 116515LN Sundust (alias "pink"); the reference names the AP 26231ST Pink."""
    got = outcome("💫26231ST 2018 Pink full set HKD230K")
    assert ("matched", "116515LN Sundust") not in got
    assert got == [("matched", "26231ST Pink")]


def test_unknown_reference_with_a_colour_is_not_the_colour_watch():
    got = outcome("🚬 25986ck pink 2013y hkd228k")
    assert all(ws != "116515LN Sundust" for _b, ws in got), got
    assert [b for b, _ in got] == ["not_in_database"]


# --- a reference with another variant code is another watch -----------------------------------------------
@pytest.mark.parametrize("line", [
    "1100S/000G-B734 23y hkd216k",
    "🔰4520V/210A-B4B3 Black 2024, HKD 193000",
])
def test_vacheron_other_strap_code_is_not_the_sibling(line):
    got = outcome(line)
    assert [b for b, _ in got] == ["not_in_database"], got


def test_vacheron_exact_code_still_matches():
    assert outcome("🔰4520V/210A-B483 Black 2024, HKD 193000") == [("matched", "4520V/210A-B483")]


# --- dotted references: the family number is no reference --------------------------------------------------
@pytest.mark.parametrize("line", [
    "⚙220.10.41.21.01.003   -23%",
    "220.10.41.21.01.003 $55800 -36%",
])
def test_omega_reference_missing_in_catalog_is_not_a_family_of_220(line):
    got = outcome(line)
    assert [b for b, _ in got] == ["not_in_database"], got


def test_omega_exact_reference_still_matches():
    assert outcome("220.12.41.21.02.002 $50000 -30%") == [("matched", "220.12.41.21.02.002")]


# --- model-variant-strap written in one go -----------------------------------------------------------------
def test_blancpain_model_variant_strap_finds_the_variant():
    got = outcome("5000-36S40-O52A  $211000-42%")
    assert got == [("matched", "5000 36S40")]


@pytest.mark.parametrize("line,ws", [
    ("5200-1110-B52A  124500-42%", "5200 1110"),
    ("AC02-12B40-63A  156000-45%", "AC02 12B40"),
])
def test_blancpain_more_real_lines(line, ws):
    assert outcome(line) == [("matched", ws)]


# --- a descriptor glued to the reference, or misspelt ---------------------------------------------------------
@pytest.mark.parametrize("line,ws", [
    ("336934green jub w9 $192000🏷", "336934 Green Jub"),
    ("🌟 124200pink N11 66k", "124200 Candy Pink"),
    ("🌟 126621choco N11 140k", "126621 Choco"),
    ("278274G Sliver Jub W11 103K", "278274g Silver Jub"),    # "Sliver"
    ("228238A Oynx N11 528K", "228238A Onyx"),                 # "Oynx"
    ("🫧126505 BIk N11//26 $454K🪵", "126505 Blk"),            # capital I for l
])
def test_glued_or_misspelt_descriptor_picks_the_variant(line, ws):
    assert outcome(line) == [("matched", ws)]


def test_reference_written_with_other_punctuation_is_the_same_reference():
    assert outcome("511.nx7071.rx n10 61200-34%") == [("matched", "511.NX.7071.RX")]


def test_full_gold_is_the_case_not_a_dial_colour():
    """"116598TBR-0001 full gold tiger": the catalogue number names the diamond-bracelet variant; "full gold" is no dial."""
    assert outcome("▪116598TBR-0001 full gold tiger🐅 2022y 1.86m HKD") == [("matched", "116598TBR Tiger Diamond Bracelet")]


@pytest.mark.parametrize("line,ws", [
    ("15510OR 2018y full gold blue HKD651K", "15510OR Blue Full Gold"),
    ("26331OR Full Gold Brown 19y hkd611k", "26331OR Brown Full Gold"),
    ("26331or brown fullgold 2019 hkd607k", "26331OR Brown Full Gold"),
    ("15500OR Full Gold Black 2021 HKD605K", "15500OR Black Full Gold"),
    ("15551or Full Gold Blue n9/2026y 710k hkd", "15551OR Blue"),
    ("🍁New 15510OR 2025  Full gold blue full set HKD816K", "15510OR Blue Full Gold"),
    # wrong variants seen in held offers on production
    ("128348A ombre green 2025 used 498k", "128348A Green Ombre"),
    ("128345A blue 2025 new HKD 506k", "128345A Blue Green"),
    ("5396g white 2021 hkd370k", "5396G White"),
])
def test_variant_named_in_the_line_is_the_variant_picked(line, ws):
    assert outcome(line) == [("matched", ws)]


def test_richard_mille_material_glued_to_the_reference():
    assert outcome("🍬 RM010RG Full diamond only watch $985K") == [("matched", "RM010 RG Full Diamond")]


# --- RM07-01 is not RM007 ------------------------------------------------------------------------------------
def test_rm07_01_is_not_rm007():
    got = outcome("RM07-01 WG Pave Diamonds Only Watch ,usdt 198.000")
    assert all(ws != "RM007 RG" for _b, ws in got), got


# --- a price is not a reference -------------------------------------------------------------------------------
def test_price_equal_to_a_catalog_reference_is_no_candidate():
    """"79000 tiff n12 35500 unadj": 35500 is the price, and the Tudor 35500 is not on offer."""
    rows = run("79000 tiff n12 35500 unadj")
    assert all(ws != "35500" for _b, ws, _r in rows)
    assert not any("35500" in (r.get("Review Reason") or "") for _b, _ws, r in rows), rows
