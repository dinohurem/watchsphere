"""Why offers were held on the Suspicious prices tab (Dec 2026 analysis of the 2,006 held WTS offers).

Parser errors found in the held offers' own dealer lines (every line below is a real production line, phone
numbers are not part of the line) and the price-check rule fixes that remove false holds.
"""
from datetime import datetime

import pytest

from app.services import market_stats as ms
from app.services import price_flags as pf
from app.services import wtb_wts_service as svc
from app.services.ws_quality.prices import parse_price


def price(text, country="HK"):
    """(amount, currency) the generator reads from a listing, with the message currency set as in a run."""
    token = svc._MESSAGE_CURRENCY.set(svc.message_currency(text, country, ""))
    try:
        info = svc.price_info(text, country, line_level=False)
        p, c, _why = svc.apply_list_price_rule(info, None)
    finally:
        svc._MESSAGE_CURRENCY.reset(token)
    return (int(p.replace(",", "")) if p else None), c


# --- parser: reference digits read as price + discount ---------------------------------------------------

@pytest.mark.parametrize("line,expected", [
    # "81015-52-002-52A": 81015 minus 52 % = 38,887 was stored/read instead of HKD 320,000
    ("81015-52-002-52A 💰320k HKD", (320000, "HKD")),
    ("⌚81015-52-002-52A  ➡HKD320,000", (320000, "HKD")),
    ("81015-52-002-52A|320k HKD", (320000, "HKD")),
    ("⌚81020-11-3370-1GM HKD:95,000", (95000, "HKD")),
    ("🟡 81008-11-3627-1CM - HKD 130k", (130000, "HKD")),
    ("5015-12B40-O52A $133000", (133000, "HKD")),
    # a real discount behind a reference that is not a price is still read
    ("WGBB0035 $129000 -32%", (87720, "HKD")),
    ("Pam03312 $69300-34", (45738, "HKD")),
])
def test_reference_digits_are_never_a_discounted_price(line, expected):
    assert price(line) == expected


# --- parser: the discount is read wherever the dealer puts it ---------------------------------------------
# Confirmed on the held offers: the discounted price matches the other dealers of the watch (+-3 %).

@pytest.mark.parametrize("line,expected", [
    ("WGTA0346 $130,000 2026/N12 -20%", (104000, "HKD")),            # month code between price and discount
    ("WGTA0343 $104,000 2026/N12 -20%", (83200, "HKD")),
    ("WJPN0086\tHKD\t249,000.00\tN10\t-21%", (196710, "HKD")),
    ("WGBA0082\tHKD\t130,000.00\tN10\t-21%", (102700, "HKD")),
    ("CAZ101AV.BA0842\tHKD\t20000 \tNov-2026\t-37%", (12600, "HKD")),
    ("Q3468430 $129,000 2026/N12 -28%", (92880, "HKD")),
    ("⌚ WGTA0342 🏷 2026/11 92K HKD retail -24%", (69920, "HKD")),   # "retail" after the price
    ("⌚ HPI01789 🏷 2026/02 655K HKD retail -20%", (524000, "HKD")),
])
def test_discount_with_month_code_or_retail_word_after_the_price(line, expected):
    assert price(line) == expected


@pytest.mark.parametrize("line,expected", [
    ("126710blro jub n12 218k", (218000, "HKD")),
    ("5270P Blue N11/26 HKD 1.54m", (1540000, "HKD")),
    ("99% new 5270P HKD 1.54m", (1540000, "HKD")),
    ("🆕 7200/50G Champ 5/2026 HKD 243K", (243000, "HKD")),
    ("WGTA0342 $92000 -21%", (72680, "HKD")),
    ("Wssa0083 N11 -20% $87200", (87200, "HKD")),     # a discount BEFORE the price is a remark (owner rule)
])
def test_no_discount_where_there_is_none(line, expected):
    assert price(line) == expected


# --- parser: "6500.00€" is 6,500 EUR, not 6,500,000 -------------------------------------------------------

def test_amount_with_cents_is_not_multiplied_by_1000():
    text = "Ref : WSPN0016\nYear : 7/2026(NEW)\n💶  6500.00€ or BH\n💷  5540.00£\n🪙  5420.00USDT"
    assert price(text, "DE") == (6500, "EUR")
    assert parse_price("WGSA0029 5420.00 USDT", "DE", None, ["WGSA0029"])[:2] == (5420, "USD")
    # dealer shorthand still works: 17,5€ is 17,500
    assert parse_price("WGSA0029 17,5€", "DE", None, ["WGSA0029"])[:2] == (17500, "EUR")


# --- parser: "$" next to an explicit currency is its conversion ------------------------------------------

def test_dollar_amount_that_converts_the_explicit_price_is_usd():
    text = "128348rbr rainbow pave\nNew 10/2026\n🇦🇪Aed367000|$100k\n🇭🇰Hk$780000|$100k\n2-5days🇺🇸$101000"
    assert price(text) == (780000, "HKD")
    # hkd amount first, "$" conversion second
    assert price("RM11-03 RG HKD1,960,000 / $252,000 usdt") == (1960000, "HKD")


def test_lone_dollar_amount_from_a_hk_number_stays_hkd():
    assert price("🌲128349 RBR A Blue $420k N2") == (420000, "HKD")
    assert price("🌲128349 RBR A Blue $420k N2", "AE") == (420000, "USD")


# --- parser: a retail price is not the dealer's price -----------------------------------------------------

def test_retail_marker_with_tilde_is_not_the_price():
    assert price("HPI01853 N12/2026\nRetail ~HK$505,000~")[0] is None
    assert price("HPI01853 N12/2026 Retail ~HK$505,000~ HK$380,000")[0] == 380000


def test_retail_price_less_discount_on_the_line():
    line = ("485.SX.717B.RX.1204 - 33 MM - HKR 109700 - 06/26 - Big Bang One Click Steel Coal Blue Diamonds "
            "🎊 Ready Stock 🎊 - less 37 % 🎊")
    assert price(line) == (69111, "HKD")


# --- price check: reference built from too little evidence -----------------------------------------------

RATES = {"USD": 1.0, "HKD": 7.8, "EUR": 0.92, "CHF": 0.88, "AED": 3.6725, "SGD": 1.34, "GBP": 0.79}


def L(price_, cur="HKD", n=0, ws="X", year=2026, cond="Unworn", dealer=None, text=None):
    usd = price_ / RATES[cur]
    return ms.Listing(id=f"l{n}", ws_code=ws, order_type="sell", dealer=dealer or f"d{n}", price=price_,
                      currency=cur, price_usd=usd, condition=cond, year=year, month=9,
                      created_at=datetime.utcnow(), extra={"text": text or f"line {n} {price_}"})


def test_another_dealer_at_the_same_price_is_evidence():
    # 5 dealers at ~100k, one dealer at 140k (+40 %). A second dealer posts 142k: the price is a market level.
    peers = [L(100_000 + i * 500, n=i + 1) for i in range(5)] + [L(142_000, n=9)]
    assert pf.classify(L(140_000, n=0), peers, RATES) is None
    # without the second dealer it stays a real outlier
    assert pf.classify(L(140_000, n=0), peers[:5], RATES)["cause"] == "real_outlier"


def test_own_reposts_and_copies_of_the_line_are_no_corroboration():
    peers = [L(100_000 + i * 500, n=i + 1) for i in range(5)]
    own_repost = L(140_000, n=8, dealer="d0")                       # same dealer, other group
    copy = L(140_000, n=9, text="same dealer line")                  # same text as the target
    target = L(140_000, n=0, text="same dealer line")
    assert pf.classify(target, peers + [own_repost, copy], RATES)["cause"] == "real_outlier"


def test_two_disagreeing_peers_are_no_reference():
    # peers 100k and 150k: the median 125k is nobody's price. 160k is 7 % above the higher peer.
    peers = [L(100_000, n=1), L(150_000, n=2)]
    assert pf.classify(L(160_000, n=0), peers, RATES) is None
    assert pf.classify(L(80_000, n=0), peers, RATES) is None
    # far from both is still flagged, in both directions
    assert pf.classify(L(1_500_000, n=0), peers, RATES) is not None
    assert pf.classify(L(40_000, n=0), peers, RATES) is not None


def test_two_agreeing_peers_still_flag_a_deviation():
    peers = [L(100_000, n=1), L(104_000, n=2)]
    assert pf.classify(L(150_000, n=0), peers, RATES)["cause"] == "real_outlier"


def test_hkd_labelled_price_is_never_suggested_as_aed_or_sgd():
    # HKD 778k vs a median that is 2.3x higher "fits" AED by chance; no dealer prices a 778k HKD line in AED.
    peers = [L(1_800_000 + i * 20_000, "HKD", n=i + 1) for i in range(5)]
    flag = pf.classify(L(778_000, "HKD", n=0), peers, RATES)
    assert flag is not None and flag["suggested_currency"] not in ("AED", "SGD")
