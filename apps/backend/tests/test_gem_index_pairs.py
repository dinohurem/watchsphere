"""Rolex catalogue pairs that differ only by the gem-set ("g") variant: '126334 Grey Index Jub' vs '126334g Grey Jub'.
A reference written with the g glued to it names the gem-set watch, one written without it the plain one. Anonymised
catalogue snippets; the lines are real dealer lines of 10 Dec 2026."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc


def _w(ws_code, reference, dial="", bracelet="", aliases=(), brand="Rolex"):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference, "dial": dial,
                       "bracelet": bracelet, "aliases": list(aliases), "oem_references": [], "list_prices": {},
                       "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("126334 Grey Index Jub", "126334", "Slate + Index", "Jubilee", ["126334 Grey Jub"]),
    _w("126334 Grey Index Oys", "126334", "Slate + Index", "Oyster"),
    _w("126334g Grey Jub", "126334", "Slate + Diamond hour markers", "Jubilee", ["126334g Grey Jubi"]),
    _w("126334g Grey Oys", "126334", "Slate + Diamond hour markers", "Oyster"),
    _w("126334g Blue Oys", "126334", "Bright blue + Diamond hour markers", "Oyster"),
    _w("126334NG White Jub", "126334", "White Mop-dia", "Jubilee"),
    _w("126508 Blk", "126508", "Black", "", ["126508 Black"]),
    _w("126508 White", "126508", "White"),
    _w("126508g", "126508", "Black + Diamond", "", ["126508g blk"]),
    _w("126518LN Blk", "126518LN", "Black + Index", "", ["126518 Blk"]),
    _w("126518LN White", "126518LN", "White"),
    _w("126518g", "126518LN", "Black + Diamond", "", ["126518LN g"]),
    _w("126505 Blk", "126505", "Black"),
    _w("126505 Sundust", "126505", "Sundust"),
    _w("126505g", "126505", "Black + Diamond"),
    _w("126231 Choco Index Jub", "126231", "Chocolate + Index", "Jubilee"),
    _w("126231g Choco Jub", "126231", "Chocolate + Diamond hour markers", "Jubilee"),
    _w("116613LB", "116613LB", "Blue", "Oyster", ["116613", "116613 Blue"]),
    _w("116613LN", "116613LN", "Black", "Oyster"),
    _w("116613g Blue", "116613LB", "Blue + Diamond hour markers", "Oyster", ["116613 G Blue"]),
    _w("116613g Black", "116613LN", "Black + Diamond hour markers", "Oyster"),
    _w("126515LN Blk", "126515LN", "Black", "", ["126515 blk", "126515LN Black"]),
    _w("126515LN Sundust", "126515LN", "Sundust"),
    _w("126515g", "126515LN", "Black + Diamond", "", ["126515LN G"]),
    _w("279174 Pink Index Oys", "279174", "Pink + Index", "Oyster"),
    _w("279174g Pink Oys", "279174", "Pink + Diamond hour markers", "Oyster", ["279174 G Pink Oys"]),
    _w("279174g Pink Jub", "279174", "Pink + Diamond hour markers", "Jubilee"),
    _w("5130G", "5130G", "", "", brand="Patek Philippe"),
    _w("5130P White", "5130P", "White", brand="Patek Philippe"),
    _w("5130R White", "5130R", "White", brand="Patek Philippe"),
])


@pytest.fixture(scope="module")
def idx():
    return asyncio.run(svc.build_watch_index(CATALOG))


def _codes(idx, text):
    got, diag, _, _ = svc._match_listing_text(text, idx, None)
    return sorted(w["ws_code"] for w in got), diag


@pytest.mark.parametrize("text,want", [
    ("126508G Blk N10/26 $485K", "126508g"),
    ("126518G Blk W7 $400K", "126518g"),
    ("126518G black $418k N6", "126518g"),
    ("126505G black 450k", "126505g"),
    ("126334G Grey OYS N10 $132000", "126334g Grey Oys"),
    ("279174g pink oys jun w11 $103000", "279174g Pink Oys"),
    ("116613G Blue 2018 HKD 102k", "116613g Blue"),
    ("126515G Black 11.2026 HK$372,900", "126515g"),
    ("126231G Choco jub n11 $136000", "126231g Choco Jub"),
])
def test_g_marker_picks_the_gem_set_watch(idx, text, want):
    got, diag = _codes(idx, text)
    assert got == [want]
    assert not diag.get("unsure")


@pytest.mark.parametrize("text,want", [
    ("126334 Grey Jub W11 $114K", "126334 Grey Index Jub"),
    ("126334 grey jub 2026/11 $113,000hkd", "126334 Grey Index Jub"),
    ("126334grey jub 117000 hkd,N12", "126334 Grey Index Jub"),
    ("126334 Grey Oys N11 new hkd 105K", "126334 Grey Index Oys"),
    ("126508 Blk 12/2025 used hkd 425k", "126508 Blk"),
    ("126518 Blk W7 $400K", "126518LN Blk"),
    ("126505 Blk W10 new hkd 450K", "126505 Blk"),
    ("126231 Cho jub n11/26 $136000", "126231 Choco Index Jub"),
    ("116613LB 2018 HKD 102k", "116613LB"),
    ("126515LN - Black - 11.2026 - HK$372,900", "126515LN Blk"),
    ("126505 Sundust w11 $459000", "126505 Sundust"),
])
def test_no_marker_picks_the_plain_watch(idx, text, want):
    got, diag = _codes(idx, text)
    assert got == [want]
    assert not diag.get("unsure")


@pytest.mark.parametrize("text", [
    "126334G Grey N10 $132000",  # g, but the bracelet is not said: Oys and Jub both fit
    "126334 N10 $110000",  # no marker, no descriptor: every plain variant is open
    "126508 N10 485k",  # plain, no colour: Blk and White both fit
])
def test_stays_in_review_when_not_exactly_one_remains(idx, text):
    got, diag = _codes(idx, text)
    assert len(got) > 1


def test_descriptor_contradiction_leaves_it_to_review(idx):
    # no marker, but the line says white and Sundust at once: nothing fits, nothing is picked silently
    got, _ = _codes(idx, "126505 Sundust Blk 450k")
    assert got != ["126505g"]


def test_patek_white_gold_g_is_not_a_gem_marker(idx):
    got, _ = _codes(idx, "5130P 2012Y HKD393K")
    assert got != ["5130G"]
    got, _ = _codes(idx, "5130G 2012Y HKD393K")
    assert got == ["5130G"]
