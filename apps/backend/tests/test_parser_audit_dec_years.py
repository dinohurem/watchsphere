"""Parser audit, Dec 2026: years the parser missed ('50th/22y', '2014 $1530000U', a warranty end date
on another line) and years the audit misread ('N6 / 84k' as 1984, 'nos2023' as no year)."""
import pytest

from app.services import wtb_wts_service as g
from app.services.parser_audit import check_year, written_years


@pytest.mark.parametrize("text,expected", [
    ("77451OR white 50th/22y hkd650k", "2022"),
    ("RM52-01 white ceramic blue skull 2014 $1530000U", "2014"),
    ("305000 (with 2 year rolex warranty till 2028 Nov)\n116519g black 2019 $275000", "2019"),
    ("126610LN black card 03/2024 warranty until 03/2029 hkd 98k", "03/24"),
    ("12/22y 126610LN $100k", "12/22"),  # a month/year date stays one
])
def test_parser_reads_the_year(text, expected):
    assert g._resolve_month_year(text, "WTS", 12, 2026)[1] == expected


def test_warranty_end_alone_is_no_card_date():
    assert g._resolve_month_year("126610LN hkd 98k warranty till 2028", "WTS", 12, 2026)[1] == ""


@pytest.mark.parametrize("line,years", [
    ("💥226570 black $85k N6 / 84k N5.", set()),  # two offers with prices, not June 1984
    ("26393st green nos2023 HKD 158000", {2023}),
    ("126610ln new2024 hkd100k", {2024}),
    ("N6/24 126610ln", {2024}),
])
def test_audit_written_years(line, years):
    assert written_years(line) == years


@pytest.mark.parametrize("text,year", [
    ("💥226570 black $85k N6 / 84k N5.", 2026),
    ("26393st green nos2023 HKD 158000", 2023),
])
def test_audit_accepts_these_offers(text, year):
    order = {"year": year, "source_text": text, "ws_code": "X", "price": 85000}
    assert check_year(order, text, text.split("\n")) == []
