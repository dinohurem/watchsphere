"""The faster matching must read exactly what the plain version read (made-up lines only)."""
import re

import pytest

from app.services import parser_rev
from app.services import wtb_wts_service as svc
from app.services.ws_quality import prices


def _plain(keys, tail):
    alternation = "|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True))
    return re.compile(r'(?<![a-zA-Z0-9])(?:' + alternation + r')' + tail)


@pytest.mark.parametrize("tail", [r'(?![a-zA-Z0-9])', r'(?![a-zA-Z0-9/\-])'])
def test_prefix_tree_pattern_finds_what_the_plain_alternation_finds(tail):
    keys = ["9991", "9991a", "9991a blue", "9991a blue jub", "9991/1a", "9991/1a-001", "77.12.3", "77.12", "a", "ab",
            "abc def", "é9", "9991a (x)", "x+y"]
    tree = re.compile(r'(?<![a-zA-Z0-9])(?:' + svc._trie_alternation(keys) + r')' + tail)
    for text in ["9991a blue jubilee 100k", "9991a blue jub 100k", "9991a blu", "9991/1a-0012", "9991/1a-001 9991/1a",
                 "77.12.34 77.12.3 77.12", "ab abc abc def abc defg", "é9 9991a (x) x+y", "z9991 9991z 9991-1", "",
                 "9991a  blue", "9991/1a/9991a"]:
        assert [m.span() for m in tree.finditer(text)] == [m.span() for m in _plain(keys, tail).finditer(text)], text


def test_line_caches_are_emptied_for_every_run():
    svc._reference_tokens("9991A black 100k")
    prices.parse_price("9991A black 100k hkd", "HK", None, ("9991A",))
    assert prices._parse_price.cache_info().currsize and svc._reference_tokens.cache_info().currsize
    svc._clear_line_caches()
    assert not prices._parse_price.cache_info().currsize and not svc._reference_tokens.cache_info().currsize


def test_price_cache_keeps_sender_currency_and_reference_apart():
    line = "9991 black 100000"
    assert prices.parse_price(line, "HK").currency == "HKD"
    assert prices.parse_price(line, "DE").currency == "EUR"
    assert prices.parse_price(line, "HK", "USD").currency == "USD"
    assert prices.parse_price("100000", "HK", None, ["100000"]).amount is None  # a list is accepted, too


def test_a_speed_only_change_keeps_the_parser_revision():
    for new, old in parser_rev.SAME_READINGS.items():
        assert parser_rev.revision(new) == old and new != old
    assert parser_rev.revision("some-later-edit") == "some-later-edit"
