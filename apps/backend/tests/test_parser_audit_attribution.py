"""Parser audit, per-line attribution (9 Dec 2026): the audit accepted a year / price / month taken from
any line of a multi-line source text, so it counted 0 of the 500+ offers that carried a neighbouring
watch's value. Every case here is a real production text."""
from datetime import datetime, timedelta

from app.services import parser_audit as pa

NOW = datetime(2026, 12, 9, 7, 0)


def offer(text, ws="5711/1R", **kw):
    base = {"_id": "o1", "order_type": "sell", "ws_code": ws, "reference": ws, "whatsapp_phone": "+85212345678",
            "source_text": text, "price": None, "currency": "HKD", "year": None, "watch_month": None,
            "condition": "Unworn", "remarks": None, "created_at": NOW - timedelta(hours=2)}
    base.update(kw)
    return base


def codes(o):
    return [f["code"] for f in pa.audit_order(o)]


def test_year_from_the_neighbouring_line_is_flagged():
    # stored 2022 (the other watch's "22y"), the line says 18y
    text = "🪀New 140.032 22y full set HKD:640000\n🛰🛰PP Stock🛰🛰\n🔮Used 5711/1R-001 18y full set HKD:1520000"
    found = pa.audit_order(offer(text, price=1520000, year=2022, condition="Used"))
    assert [f["code"] for f in found] == ["YEAR_NOT_IN_LINE"]
    assert "2018" in found[0]["why"]


def test_year_only_on_a_sibling_line_when_own_line_has_none():
    text = "→ 116618 2016 HKD248k\n→ 116688 benz naked HKD265k"
    assert codes(offer(text, ws="116688", price=265000, year=2016, condition="Used")) == ["YEAR_FROM_NEIGHBOR_LINE"]


def test_year_on_a_header_or_continuation_line_is_fine():
    assert codes(offer("Rolex 2024 stock\n126610 black hkd100k", ws="126610", price=100000, year=2024)) == []
    assert codes(offer("126610 black\n2024 full set\nhkd100k", ws="126610", price=100000, year=2024)) == []


def test_recent_year_with_an_n_month_is_not_taken_from_the_neighbour():
    text = "363.179 2026 538.000hk\n228238a black n11 567.000hk"
    assert "YEAR_FROM_NEIGHBOR_LINE" not in codes(offer(text, ws="228238A", price=567000, year=2026, watch_month=11))


def test_dates_and_stock_ids_do_not_split_a_block():
    text = "🏷 Cartier W6920046\n🔖 17544\n💰 €2950\n📦 pre-owned"
    assert codes(offer(text, ws="W6920046", price=2950, currency="EUR", condition="Used")) == []
    text = "VIP STOCK - ROLEX 2026-12-09\n👍126518LN gold\n$391,000"
    assert codes(offer(text, ws="126518LN", price=391000, year=2026, watch_month=12)) == []


def test_month_not_in_line():
    text = "IW357417 Pink N4/2024 35k\nIW503605 Blue N10 28900"
    assert "MONTH_NOT_IN_LINE" in codes(offer(text, ws="IW503605", price=28900, year=2026, watch_month=4))
    # N12 on the line under the reference is its own; "W10/W11" lists two months
    assert codes(offer("5738R-001\nN12 $298000", ws="5738R", price=298000, year=2026, watch_month=12)) == []
    assert codes(offer("126518 Mete W10/W11 545K/546k", ws="126518", price=545000, year=2026, watch_month=10)) == []


def test_header_date_taken_as_the_month_is_flagged():
    text = "價錢更新\n7/12/2026\n5172G salmon N10 $458000"
    assert "MONTH_NOT_IN_LINE" in codes(offer(text, ws="5172G", price=458000, year=2026, watch_month=7))


def test_month_from_the_neighbour_when_own_line_has_none():
    text = "5811-1g N9/2026 hkd1.72M\n5726/1A blue 2023Year Used HKD1035000"
    assert "MONTH_FROM_NEIGHBOR_LINE" in codes(offer(text, ws="5726/1A", price=1035000, year=2023, watch_month=9, condition="Used"))


def test_price_from_the_neighbouring_line():
    # real: 6000V/110A-B544 stored 623000, the price of the line above
    text = "6000T-000P-B347 white card hkd623k\n6000V/110A-B544 26y hkd1.177m"
    assert codes(offer(text, ws="6000V/110A-B544", price=623000, year=2026)) == ["PRICE_FROM_NEIGHBOR_LINE"]
    assert codes(offer(text, ws="6000V/110A-B544", price=1177000, year=2026)) == []


def test_price_notations_spaced_m_cny_w_and_glued_numbers():
    for line, price in [("15407OR.Black 2021hkd 1.65 m", 1650000), ("5726A NOS 2023 - 712.000HKD / 61w人民币", 610000),
                        ("441.ERG.6610.RX,new n8,210000", 210000), ("26715or white $715,000,2022y", 715000),
                        ("5712R 2023 used 1,12mHKD", 1120000), ("RM037 2020·$1.85MHKD", 1850000)]:
        assert "PRICE_NOT_IN_LINE" not in codes(offer(line, ws="X1234", price=price))


def test_price_magnitude():
    found = pa.audit_order(offer("126610LN 2023 HKD 1.86m", ws="126610LN", price=18600000, year=2023))
    assert [f["code"] for f in found] == ["PRICE_MAGNITUDE"]


def test_currency_mismatch_and_its_ambiguities():
    assert codes(offer("126610LN 2023 235k usdt", ws="126610LN", price=235000, year=2023)) == ["CURRENCY_MISMATCH"]
    # two currencies on the line, a footer that mentions USDT, a dollar sign with USD stored
    assert codes(offer("126610LN 2023 420kHKD/52,700USD", ws="126610LN", price=420000, year=2023)) == []
    assert codes(offer("278383G Green\nN10/2026\n$216k\nWelcome cash and Usdt", ws="278383G", price=216000,
                       year=2026, watch_month=10)) == []
    assert codes(offer("4920G White 2016  $8900  HKD69k", ws="4920G", price=8900, currency="USD", year=2016)) == []


def test_condition_contradicting_the_own_line():
    assert codes(offer("4600V/200A-H127 Used 2023 200k hkd", ws="4600V/200A-H127", price=200000, year=2023)) == [
        "CONDITION_CONTRADICTS_LINE"]
    text = "Used 49150/000R-9338 only watch 210k hkd\nNew 4600V/200A-H127 N11/26y 200k hkd"
    assert codes(offer(text, ws="4600V/200A-H127", price=200000, year=2026, watch_month=11, condition="Used")) == [
        "CONDITION_CONTRADICTS_LINE"]
    # "like new", a new card, a block that says both, and a request are not contradictions
    for t in ("126500 2023 like new 233k", "126500 New Paper 09/2020 HKD 233k", "126500 new, used strap 233k"):
        assert "CONDITION_CONTRADICTS_LINE" not in codes(offer(t, ws="126500", price=233000, condition="Used", year=2023))
    assert codes(offer("WTB 124273 only new or like new", ws="124273", order_type="buy", condition="Used")) == []


def test_wrong_block_ignores_dates_and_stock_ids():
    text = "🏷 Cartier WSCL0006\n🔖 17554\n💰 €2300\n📦 pre-owned"
    assert "WRONG_BLOCK" not in codes(offer(text, ws="WSCL0006", price=2300, currency="EUR", condition="Used"))
