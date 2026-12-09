"""Unsure root causes, part 2: the dial / bracelet check of the offer guard (real dealer lines, Dec 2026)."""
import pytest

from app.services.ws_quality import variants

BLANCPAIN = {"reference": "6106 4628", "oem_references": [], "aliases": [],
             "dial": "Diamond hour markers", "bracelet": None}


@pytest.mark.parametrize("line", [
    "6106-4628-95A   $140000 -40%",
    "15.used 6106 4628 55A  19Y fullset 60400HKD",
    "3663A-4654-55B 157500 -36%",
    "6104-4654-55A $122000-41%",
])
def test_strap_code_after_a_reference_is_not_an_index(line):
    """"95A" / "55A" is Blancpain's strap code. It was read as the baguette index 'A' and contradicted the
    catalog's diamond hour markers: 50 of the pending Unsure rows."""
    assert not variants.check(line, "6106 4628", BLANCPAIN).startswith("conflict")


def test_rolex_glued_index_letters_are_still_read():
    assert "vi" in variants.words("126233VIIX green ROM JUB")["index"]
    assert "vi" in variants.words("126231vi grey jub")["index"]
    assert "ng" in variants.words("278274NG white jub")["index"]


VC = {"reference": "5520V/210A-B686", "oem_references": [], "aliases": [], "dial": "Silver", "bracelet": None}


@pytest.mark.parametrize("line", [
    "5520V/210A-B686 Panda N11 $285,000",
    "🃏 5520V/210A-B686 Panda N11 HKD285,000",
    "5520V/210A-B686 white N11 $285,000",
])
def test_panda_white_and_silver_are_one_dial_family(line):
    assert not variants.check(line, "5520V/210A-B686", VC).startswith("conflict")


@pytest.mark.parametrize("line", [
    "5520V/210A-B686 black N11 $285,000",
    "5520V/210A-B686 grey N11 $285,000",
    "5520V/210A-B686 blue N11 $285,000",
])
def test_other_colours_still_contradict_a_silver_dial(line):
    assert variants.check(line, "5520V/210A-B686", VC).startswith("conflict")


def test_patek_suffix_letter_is_not_an_index():
    # 4920g-001 / 5164G: "G" is white gold, not "diamond index"
    assert "dia" not in variants.words("4920g-001 white 2016y hkd69k").get("index", set())
