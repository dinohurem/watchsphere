"""Weekly hand check, Dec 21 2026: a guessed currency fed the medians that guessed the next one,
a year read from inside a dotted reference, and 'new10' as the N-month. Made-up lines only."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.services import offer_lifecycle as lifecycle
from app.services.ws_quality.dates import read_date
from app.services.ws_quality.evidence import currency_guessed

HK = "+852 5555 0100"
US = "+1 555 010 0199"


@pytest.mark.parametrize("text,currency,phone,guessed", [
    ("XY0001 N10 150K", "USD", HK, True),        # bare amount from Hong Kong kept as USD: a guess
    ("XY0001 N10 $150000", "USD", HK, True),     # a plain "$" names no currency
    ("XY0001 N10 150K", "HKD", HK, False),       # the sender's home currency
    ("XY0001 N10 150k usdt", "USD", HK, False),  # written by the dealer
    ("XY0001 N10 hkd 150k", "HKD", HK, False),
    ("XY0001 N10 $15000", "USD", US, False),     # home currency of a US number
    ("", "USD", HK, False),                      # made in the app: chosen by the user
    ("XY0001 N10 150K", "USD", None, False),
])
def test_currency_guessed(text, currency, phone, guessed):
    assert currency_guessed(text, currency, phone) is guessed


def _offer(i, usd, text, currency, phone):
    return SimpleNamespace(order_type="sell", ws_code="XY0001", usd_price=usd, whatsapp_phone=phone,
                           user_id=None, created_at=datetime(2026, 12, 1, 10, i), source_text=text,
                           currency=currency)


def test_reference_price_ignores_guessed_currencies():
    hk = [f"+852 5555 01{i:02d}" for i in range(10)]
    guessed = [_offer(i, 150000, "XY0001 N10 150K", "USD", hk[i]) for i in range(5)]
    assert "XY0001" not in lifecycle.reference_prices(guessed)  # five guesses are no reference
    written = [_offer(i, 19000, "XY0001 N10 hkd148k", "HKD", hk[5 + i]) for i in range(5)]
    ref = lifecycle.reference_prices(guessed + written)
    assert ref["XY0001"] == (19000, 5)
    assert "XY0001" not in lifecycle.reference_prices(guessed[:4] + written[:1])
    # A dealer whose newest offer is a guess counts with the older one that states its currency.
    newer_guess = [_offer(20 + i, 150000, "XY0001 N10 150K", "USD", hk[5 + i]) for i in range(5)]
    assert lifecycle.reference_prices(written + newer_guess)["XY0001"] == (19000, 5)


@pytest.mark.parametrize("line,year,month", [
    ("26999ST.OO.2000ST.09 blue 2023y hkd300k", 2023, None),  # 2000 belongs to the reference
    ("15999ST.OO.2010ST.01 grey hkd200k", None, None),
    ("CAZ2099.BA0000 25y", 2025, None),
    ("999.NX.2010.RX.0000 $90000 -30 12/2026", 2026, 12),     # Hublot style: 2010 is the reference
    ("126999 green new10 hkd100k", 2026, 10),                # new10 = N10
    ("126999 green new10/25 hkd100k", 2025, 10),
    ("126999 renew10 hkd100k", None, None),
])
def test_dates(line, year, month):
    d = read_date(line, ref_month=12, ref_year=2026)
    assert (d.year, d.month) == (year, month)
