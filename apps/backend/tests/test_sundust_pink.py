"""A Sundust dial is pink: "<ref> pink" without a diamond word leaves the plain Sundust / diamond Pink variant
open (review) instead of picking the dial that spells "pink". Made-up catalogue, no production rows."""
import asyncio
import json

import pytest

from app.services import wtb_wts_service as svc


def _w(ws_code, reference, dial, aliases=()):
    return json.dumps({"ws_code": ws_code, "brand": "Rolex", "model": "Daytona", "reference": reference,
                       "dial": dial, "bracelet": "Oyster", "aliases": list(aliases), "oem_references": [],
                       "list_prices": {}, "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("999505 Sundust", "999505", "Sundust Index"),
    _w("999505A Sundust", "999505", "Pink Bag-dia", ["999505a Sundust"]),
    _w("999505 Black", "999505", "Black Index"),
    _w("999506 Pink", "999506", "Pink Index"),
    _w("999506 Black", "999506", "Black Index"),
])


@pytest.fixture(scope="module")
def index():
    return asyncio.run(svc.build_watch_index(CATALOG))


def _by_ref(index, ref, tokens):
    diag = {}
    got = svc.match_watch_by_ref(ref, index, line_tokens=tokens, diag=diag)
    return sorted(w["ws_code"] for w in got), bool(diag.get("unsure"))


@pytest.mark.parametrize("tokens", [["pink"], ["old", "pink"], ["pink", "new", "card"], ["sundust"]])
def test_pink_alone_leaves_sundust_or_diamond_open(index, tokens):
    assert _by_ref(index, "999505", tokens) == (["999505 Sundust", "999505A Sundust"], True)


@pytest.mark.parametrize("tokens", [["pink", "dia"], ["dia", "pink"]])
def test_a_diamond_word_still_names_the_diamond_variant(index, tokens):
    assert _by_ref(index, "999505", tokens) == (["999505A Sundust"], False)


def test_pink_still_picks_a_pink_dial_without_sundust_sibling(index):
    assert _by_ref(index, "999506", ["pink"]) == (["999506 Pink"], False)


def test_a_list_line_with_pink_goes_to_review():
    txt = "[08.12.26, 10:00:00] +852 5555 0100: 999505 pink 2019 hkd300k\n999505 black 2020 hkd250k\n"
    out = asyncio.run(svc.process_generation(txt_content=txt, mode="WTS", ref_month=12, ref_year=2026,
                                             group_name="Test group", jsonl_content=CATALOG))["rows"]
    got = sorted((b, r.get("WS-Code") or "") for b, rows in out.items() for r in rows)
    assert got == [("matched", "999505 Black"), ("needs_review", "")]


@pytest.mark.parametrize("tokens", [["pink", "2020", "used", "-", "hkd"], ["pink", "/", "used", "|"]])
def test_punctuation_is_no_descriptor(index, tokens):
    assert _by_ref(index, "999505", tokens) == (["999505 Sundust", "999505A Sundust"], True)


def test_a_hyphenated_word_counts_with_its_parts():
    cat = "\n".join([_w("999507g", "999507", "Black + Diamond", ["999507 black diamond"]),
                     _w("999507 Blk", "999507", "Black", ["999507 black"])])
    idx = asyncio.run(svc.build_watch_index(cat))
    assert _by_ref(idx, "999507", ["black,", "diamond-set"]) == (["999507g"], False)
