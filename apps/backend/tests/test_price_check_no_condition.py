"""Suspicious prices (Kenan, 28 Nov 2026): '5726a blk 2026yr 63000usdt' went live three times. It has no
condition, so it was only compared with the few offers without a condition, and the three copies posted
by three numbers confirmed each other. Now: no condition -> every offer of the same WS code + year, and
copies of the same line count once (the target's own copies not at all)."""
from datetime import datetime

from app.services import fx
from app.services import market_stats as ms
from app.services import price_flags

RATES = dict(fx.SEED_RATES)


def L(i, price_usd, year, cond, text, dealer=None):
    return ms.Listing(id=str(i), ws_code="5726A", order_type="sell", dealer=dealer or f"d{i}",
                      price=price_usd, currency="USD", price_usd=price_usd, condition=cond, year=year,
                      month=None, created_at=datetime(2026, 11, 26), extra={"text": text})


def market():
    unworn = [L(100 + i, p, 2026, "Unworn", f"5726A N{i}/26 HKD{p}") for i, p in
              enumerate([95807, 99640, 100023, 98618, 101556, 98362, 99001])]
    none = [L(200, 99640, 2026, None, "5726A-001 26y hkd780k"), L(201, 97724, 2026, None, "5726A-001 HK$765,000")]
    copies = [L(300 + i, 63000, 2026, None, "5726a blk 2026yr 63000usdt") for i in range(3)]
    return unworn + none + copies


def test_offer_without_condition_compared_with_every_condition_and_its_copies_do_not_count():
    peers = market()
    target = peers[-1]
    flag = price_flags.classify(target, peers, RATES)
    assert flag is not None
    assert flag["offer_count"] == 9          # 7 unworn + 2 without condition, none of the 63k copies
    assert flag["deviation_pct"] < -30


def test_copies_by_other_numbers_count_once():
    a = L(1, 100000, 2026, "Unworn", "🔥 5726A\t11/2026\t783000")
    b = L(2, 100000, 2026, "Unworn", "5726A 11/2026 783000")
    c = L(3, 101000, 2026, "Unworn", "5726A 10-2026 790000hkd")
    t = L(4, 99000, 2026, "Unworn", "5726A 2026 775k")
    assert [p.id for p in ms._independent(t, [a, b, c])] == ["1", "3"]


def test_with_condition_still_compared_with_same_condition_only():
    peers = [L(1, 100000, 2026, "Unworn", "a"), L(2, 101000, 2026, "Unworn", "b"),
             L(3, 60000, 2026, "Used", "c"), L(4, 61000, 2026, "Used", "d")]
    t = L(5, 99000, 2026, "Unworn", "e")
    basis = ms.outlier_basis(t, peers)
    assert {p.id for p in basis[2]} == {"1", "2"}


def test_fair_price_without_condition_passes():
    peers = market()[:-3]
    t = L(9, 98000, 2026, None, "5726a 2026 765k")
    assert price_flags.classify(t, peers, RATES) is None
