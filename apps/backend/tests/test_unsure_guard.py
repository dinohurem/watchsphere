"""Unsure root causes, part 4: lines the guard held although the dealer named the watch (real lines, Dec 2026)."""
import pytest

from app.services.ws_quality import guard
from app.services.ws_quality.evidence import names_watch, reference_tokens, watch_forms


def _named(line, ws, reference="", aliases=()):
    forms, short = watch_forms(ws, reference, (), aliases)
    return names_watch(line, forms, short)


@pytest.mark.parametrize("line,ws,reference", [
    ("🗿 RM037RG Full Drill Black|2017|HKD 1,300,000", "RM037 RG Full Diamond Black Lip", "RM037"),
    ("🗿 RM17-01RG Snow Drill|2026|USDT 570,000", "RM17-01 RG Snow Diamond", "RM17-01"),
    ("💛RM74-01TI  4/2026 380000usdt", "RM74-01", "RM74-01"),
    ("🟢 Used RM039ti 2017y cards 647k hkd", "RM039", "RM039"),
])
def test_richard_mille_material_suffix_still_names_the_watch(line, ws, reference):
    """RM037RG / RM74-01TI / RM39-01ti: the material is glued to the reference. 'The line names another
    reference (RM037RG)' held the offer."""
    assert _named(line, ws, reference, aliases=["RM 74-01", "RM039"])


def test_richard_mille_other_number_is_still_another_watch():
    assert not _named("RM11-03 white 2025 490k hkd", "RM17-01 RG Snow Diamond", "RM17-01")
    assert not _named("RM037RG 2017 1.3m", "RM07-01 Black Ceramic", "RM07-01")


def test_guard_accepts_an_rm_line_with_material_suffix():
    v = guard.check_offer(side="WTS", ws_code="RM74-01", price=380000, currency="USD",
                          source_line="💛RM74-01TI  4/2026 380000usdt",
                          catalog={"reference": "RM74-01", "oem_references": ["RM74-01"], "aliases": []})
    assert v.decision == "accept", v.reasons
