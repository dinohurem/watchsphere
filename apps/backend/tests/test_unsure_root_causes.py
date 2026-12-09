"""Why dealer lines landed on the approval page's Unsure tab although the parser could read them.

Every line below is a real dealer line from the pending Unsure items (Dec 2026, phone numbers removed).
Each class of line was held for a reason the parser/guard could have resolved on its own.
"""
import pytest

from app.services.ws_quality.discount import find_discount
from app.services.ws_quality.evidence import price_readings


# --- 1. a hyphenated reference is not "price -discount%" ---------------------------------------------------
# "81010-11-131-11A $114000 -25%" was read as 81010 minus 11 % = 72,099 HKD (the reference's own digits),
# "5015-12B30-B52A $133000 -44%" as 5015 minus 12 % = 4,413 HKD. The guard then held every one of them
# because the price was not on the line.
REF_THEN_DISCOUNT = [
    ("81010-11-131-11A $114000 -25%", 114000, 25.0, 85500),
    ("81006-11-3626-1CM $169000 -20%", 169000, 20.0, 135200),
    ("5015-12B30-B52A  $133000  -44%", 133000, 44.0, 74480),
    ("5000-36S30-B52A  $211000  -40%", 211000, 40.0, 126600),
    ("5000-36S40-O52A  $211000-42%", 211000, 42.0, 122380),
    ("💞 81006-11-3626-1CM $169000 -20%", 169000, 20.0, 135200),
]


@pytest.mark.parametrize("line,base,pct,price", REF_THEN_DISCOUNT)
def test_reference_digits_are_not_a_list_price(line, base, pct, price):
    d = find_discount(line)
    assert d is not None, line
    assert (d.base, d.pct, d.price) == (base, pct, price)


@pytest.mark.parametrize("line", [
    "81010-11-131-11A",          # reference only
    "5015-12B30-B52A 133000",    # no discount at all
    "1100S/000G-B734 23y hkd216k",
])
def test_reference_alone_is_no_discount(line):
    assert find_discount(line) is None


@pytest.mark.parametrize("line,base,pct", [
    ("565000-25%", 565000, 25.0),
    ("$63000-17%", 63000, 17.0),
    ("hkd93k-31%", 93000, 31.0),
    ("33200 -14", 33200, 14.0),
    ("W2SA0033 - $85,500 -15 11/2026", 85500, 15.0),
    ("Pam01466 N7💰130200-33%", 130200, 33.0),      # an emoji after the month code must not glue them into a "reference"
    ("N7💰130200-33%", 130200, 33.0),
])
def test_plain_discounts_still_read(line, base, pct):
    d = find_discount(line)
    assert d is not None and (d.base, d.pct) == (base, pct)


# --- 2. the guard must see the price the parser calculated from "list price - discount" -----------------------
GUARD_DISCOUNT_LINES = [
    ("WGSA0107 N10 $252000-23.%", 194040),                       # "23.%"
    ("220.10.30.20.60.001 $54900 -27.5% (COMING 8-9/12)", 39803),  # half-up rounding: 39802.5 -> 39,803
    ("♠ WGBA0025 N11 ~HKD168,000~ -21%", 132720),                # struck-through price
    ("W2SA0033 - $85,500 -15 11/2026", 72675),                   # no "%"
    ("💞WGBA0081 N11 $130000 hkd-22%", 101400),                  # currency between price and discount
    ("🃏 IW328907 Blue N9 ~HKD97,900~ -29%", 69509),
    ("WSSA0096 N8 $68.5k -18.5%", 55827),
    ("1225V/200R-H015 - $438,000 -28 2/2026", 315360),
]


@pytest.mark.parametrize("line,price", GUARD_DISCOUNT_LINES)
def test_guard_sees_the_discounted_price(line, price):
    assert price in price_readings(line), (line, sorted(price_readings(line))[:12])
