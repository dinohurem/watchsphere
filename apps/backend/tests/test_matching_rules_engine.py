"""Matching rules engine, with the rules from Kenan's spec (Dec 2026)."""
import json

from app.services import matching_rules as mr

RATES = {"USD": 1.0, "HKD": 7.8, "EUR": 0.9}
COLOURS = ["blue", "grey", "gray", "black", "blk", "-011", "-001"]
SPEC_FILE = [
    {"id": "pp-5990-1a-blue-year", "active": True, "priority": 100, "scope": {"reference": "5990/1A"},
     "when": {"text_none": COLOURS, "year_min": 2022}, "then": {"action": "assign", "ws_code": "5990/1A Blue"}},
    {"id": "pp-5990-1a-grey-year", "active": True, "priority": 100, "scope": {"reference": "5990/1A"},
     "when": {"text_none": COLOURS, "year_max": 2020}, "then": {"action": "assign", "ws_code": "5990/1A Grey"}},
    {"id": "pp-5990-1a-by-price", "active": True, "priority": 200,
     "scope": {"ws_code": ["5990/1A Blue", "5990/1A Grey"]}, "when": {"text_none": COLOURS},
     "then": {"action": "by_price", "tolerance": 10}},
    {"id": "ap-15416ce-not-cd", "active": True, "priority": 10, "scope": {"ws_code": ["15416CD"]},
     "when": {"text_any": ["15416ce"]}, "then": {"action": "forbid"}},
    {"id": "all-ignore-parts", "active": True, "priority": 1, "scope": {"brand": "*"},
     "when": {"text_any": ["bracelet only", "links only", "box only", "card only", "dial only", "bezel only"]},
     "then": {"action": "ignore"}},
]


def _rs(rules=SPEC_FILE, **watch_extra):
    watches = {}
    for code, brand, ref in [("5990/1A Blue", "Patek Philippe", "5990/1A-001"),
                             ("5990/1A Grey", "Patek Philippe", "5990/1A-011"),
                             ("15416CD", "Audemars Piguet", "15416CD"),
                             ("15416CE", "Audemars Piguet", "15416CE"),
                             ("5726A", "Patek Philippe", "5726A")]:
        watches[code.lower()] = {"ws_code": code, "brand": brand, "reference": ref,
                                 **watch_extra.get(code, {})}
    return mr.RuleSet(rules=sorted(rules, key=lambda r: r["priority"]), watches=watches,
                      medians={("5990/1a blue", None): 1_250_000 / 7.8, ("5990/1a grey", None): 870_000 / 7.8},
                      rates=RATES)


def test_normalize_treats_separators_and_case_alike():
    for a in ("5990 1A", "5990-1A", "5990/1A", "5990.1a"):
        assert mr.contains(mr.normalize(f"WTS {a} 2023"), "5990/1A")
    assert mr.contains(mr.normalize("15416ce full set"), "15416CE")
    assert not mr.contains(mr.normalize("bluestone"), "blue")
    # a phrase never spans a break ("|", ",", new line ...)
    assert not mr.contains(mr.normalize("228235 SLATE DIAL | ONLY 2026"), "dial only")
    assert not mr.contains(mr.normalize("dial,\nonly"), "dial only")
    assert mr.contains(mr.normalize("Dial-only, 2026"), "dial only")
    import re
    assert re.search(mr.word_regex("box only"), "BOX-ONLY 2024", re.I)


def test_variant_by_year():
    rs = _rs()
    blue = mr.evaluate(mr.RowFacts("5990/1A 2023 full set", ws_code="5990/1A Grey", year=2023), rs)
    assert (blue.action, blue.ws_code, blue.rule_id) == ("assign", "5990/1A Blue", "pp-5990-1a-blue-year")
    grey = mr.evaluate(mr.RowFacts("5990 1a 2019", candidates=["5990/1A Blue", "5990/1A Grey"], year=2019), rs)
    assert (grey.action, grey.ws_code) == ("assign", "5990/1A Grey")
    # colour word written: no rule, the AI result stays
    kept = mr.evaluate(mr.RowFacts("5990/1A blue 2019", ws_code="5990/1A Blue", year=2019), rs)
    assert kept.action == "keep"


def test_variant_by_price_when_year_does_not_decide():
    rs = _rs()
    d = mr.evaluate(mr.RowFacts("5990/1A 1.25M", ws_code="5990/1A Grey", price=1_250_000, currency="HKD"), rs)
    assert (d.action, d.ws_code, d.rule_id) == ("assign", "5990/1A Blue", "pp-5990-1a-by-price")
    d = mr.evaluate(mr.RowFacts("5990/1A 870k", ws_code="5990/1A Blue", price=870_000, currency="HKD"), rs)
    assert (d.action, d.ws_code) == ("assign", "5990/1A Grey")
    d = mr.evaluate(mr.RowFacts("5990/1A 1.05M", ws_code="5990/1A Blue", price=1_050_000, currency="HKD"), rs)
    assert d.action == "review" and d.rule_id == "pp-5990-1a-by-price"
    d = mr.evaluate(mr.RowFacts("5990/1A", ws_code="5990/1A Blue"), rs)
    assert d.action == "review"  # no price, no year


def test_forbidden_match_and_ignore():
    rs = _rs()
    d = mr.evaluate(mr.RowFacts("AP 15416CE 2025", ws_code="15416CD"), rs)
    assert (d.action, d.rule_id) == ("review", "ap-15416ce-not-cd")
    assert mr.evaluate(mr.RowFacts("AP 15416CD 2025", ws_code="15416CD"), rs).action == "keep"
    d = mr.evaluate(mr.RowFacts("5990/1A bracelet only 20k", ws_code="5990/1A Blue"), rs)
    assert (d.action, d.rule_id) == ("ignore", "all-ignore-parts")


def test_production_years_and_price_limits():
    rs = _rs(**{"15416CD": {"produced_from": 2025}, "5726A": {"price_floor": 70_000}})
    d = mr.evaluate(mr.RowFacts("15416CD 2023", ws_code="15416CD", year=2023), rs)
    assert (d.action, d.rule_id) == ("review", mr.PRODUCTION_RULE_ID)
    assert mr.evaluate(mr.RowFacts("15416CD 2025", ws_code="15416CD", year=2025), rs).action == "keep"
    d = mr.evaluate(mr.RowFacts("5726A 400k", ws_code="5726A", price=400_000, currency="HKD"), rs)
    assert (d.action, d.rule_id) == ("review", mr.PRICE_LIMIT_RULE_ID)  # 51k USD < 70k
    # an assigned watch is checked against its own production years
    rs = _rs(**{"5990/1A Blue": {"produced_from": 2024}})
    d = mr.evaluate(mr.RowFacts("5990/1A 2023", ws_code="5990/1A Grey", year=2023), rs)
    assert (d.action, d.rule_id) == ("review", mr.PRODUCTION_RULE_ID)


def test_when_conditions_side_group_dealer_country_price():
    rule = {"id": "r", "priority": 5, "scope": {"brand": "*"},
            "when": {"side": "WTB", "group": "hk deal", "dealer_number": "85291234567", "dealer_country": "HK",
                     "price_min": 10_000, "price_max": 20_000, "currency": "USD"},
            "then": {"action": "review"}}
    rs = _rs(rules=[rule])
    f = mr.RowFacts("x", ws_code="5726A", side="WTB", group="HK Deal Group", dealer="+852 9123 4567",
                    country="HK", price=100_000, currency="HKD")
    assert mr.evaluate(f, rs).action == "review"
    f.side = "WTS"
    assert mr.evaluate(f, rs).action == "keep"


def test_apply_to_buckets_moves_rows():
    rs = _rs()
    matched = [
        {"WS-Code": "15416CD", "Original Text": "15416CE 2025", "Monat/Jahr": "2025", "Preis": "", "Nachrichten Art": "WTS"},
        {"WS-Code": "5990/1A Grey", "Original Text": "5990/1A 2023", "Monat/Jahr": "2023", "Preis": "", "Nachrichten Art": "WTS"},
        {"WS-Code": "5990/1A Blue", "Original Text": "5990/1A box only", "Monat/Jahr": "", "Preis": "", "Nachrichten Art": "WTS"},
    ]
    review = [{"WS-Code": "", "Original Text": "5990/1A 2019", "Monat/Jahr": "2019", "Preis": "",
               "Nachrichten Art": "WTS", "_candidates": [{"ws_code": "5990/1A Blue"}, {"ws_code": "5990/1A Grey"}],
               "Review Reason": "Ambiguous match"}]
    discarded = []
    counts = mr.apply_to_buckets(rs, "WTS", matched, review, discarded)
    assert [r["WS-Code"] for r in matched] == ["5990/1A Blue", "5990/1A Grey"]
    assert matched[1]["_rule_id"] == "pp-5990-1a-grey-year" and "Review Reason" not in matched[1]
    assert [r["WS-Code"] for r in review] == ["15416CD"] and review[0]["_rule_review"]
    assert discarded[0]["_discard_reason"].startswith("Rule all-ignore-parts")
    assert counts == {"ap-15416ce-not-cd": 1, "pp-5990-1a-blue-year": 1, "all-ignore-parts": 1,
                      "pp-5990-1a-grey-year": 1}


def test_spec_file_parses():
    for line in SPEC_FILE:
        json.dumps(line)
