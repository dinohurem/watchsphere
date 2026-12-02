"""Kenan, 1 Dec 2026: a Meteorit got the Sundust price from the line above, and 15416CE (not in
the catalog) became a 15416CD. Matched rows are checked against their own line."""
import pytest

from app.services.pipeline import price_on_other_line, reference_letters_differ, same_line_check

SUNDUST_METEORIT = "126505Sundust n11 $465000\n126515mete n11 $575000"


def test_price_from_the_line_above_is_caught():
    assert price_on_other_line(SUNDUST_METEORIT, "126515LN", 465000) is True


@pytest.mark.parametrize("text,reference,price", [
    (SUNDUST_METEORIT, "126505", 465000),                              # Sundust: own line
    (SUNDUST_METEORIT, "126515LN", 575000),                            # Meteorit, right price
    ("Rolex\n126610LN\n2024 full set\nHKD 120,000", "126610LN", 120000),  # block: price below
    ("126610LN 2024\n126610LV 2023\n120k\n130k", "126610LN", 120000),   # refs first, prices after
    ("126610ln n11 120k\n126610lv 135k", "126610LN", 120000),           # "k" prices
    ("126505 sundust 465000\n126515mete 2026", "126515LN", 465000),     # own line: only a year
    ("126610LN 1.25M", "126610LN", 1250000),
])
def test_legitimate_layouts_pass(text, reference, price):
    assert price_on_other_line(text, reference, price) is False


@pytest.mark.parametrize("text,reference,written", [
    ("15416ce Black ceramic\n2023Year fullset\n295000 USDT", "15416CD.OO.1225CD.01", "15416CE"),
    ("126610lv", "126610LN", "126610LV"),
    ("5167r 2024", "5167A-001", None),           # one letter: too often a colour code
    ("278288g green", "278288RBR", None),        # colour code, not the reference letters
    ("116518yml 2019", "116518LN", None),        # Pikachu: 3 letters vs 2
    ("15416cd blue", "15416CD.OO.1225CD.01", None),
    ("126515mete n11", "126515LN", None),        # a word, not reference letters
    ("126610 new", "126610LN", None),            # letters not attached to the digits
    ("126500lnw", "126500LN", None),             # LN + w(hite)
    ("5711/1a 2024", "5711/1A-010", None),       # reference without letters after the digits
    ("15416ce or 15416cd", "15416CD.OO.1225CD.01", None),
])
def test_reference_letters(text, reference, written):
    assert reference_letters_differ(text, reference) == written


def test_known_spelling_of_the_watch_is_not_a_different_reference():
    assert reference_letters_differ("126610lv", "126610LN", ("126610LN Hulk", "126610LV", "126610LV Starbucks")) is None


def test_same_line_check_uses_the_ai_choice_not_the_row_code():
    row = {"WS-Code": "126505 Sundust", "Preis": "465,000 HKD",
           "_meta": {"source_text": SUNDUST_METEORIT,
                     "candidates": [{"ws_code": "126505 Sundust", "reference": "126505"},
                                    {"ws_code": "126515LN Meteorit", "reference": "126515LN"}]}}
    assert same_line_check(row) == (None, None)
    assert same_line_check(row, "126515LN Meteorit") == ("unsure", "Price stands on another watch's line")
