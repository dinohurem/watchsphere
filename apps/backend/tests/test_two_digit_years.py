"""'10/92 fullset' is a 1992 card date (Dec 2026: read as 2092, dropped as a future date)."""
from app.api.v1.endpoints.whatsapp import parse_month_year
from app.services.offer_lifecycle import reading_matches_line
from app.services.ws_quality.dates import expand_year, read_date
from app.services.wtb_wts_service import normalize_month_year


def test_expand_year():
    assert expand_year(26, 2026) == 2026 and expand_year(27, 2026) == 2027
    assert expand_year(92, 2026) == 1992 and expand_year(87, 2026) == 1987
    assert expand_year(5, 2026) == 2005 and expand_year(2024) == 2024


def test_vintage_card_dates_are_kept():
    assert normalize_month_year("10/92", 12, 2026, "WTB") == "10/92+"
    assert normalize_month_year("05/87", 12, 2026, "WTS") == "05/87"
    assert normalize_month_year("02/26", 12, 2026, "WTS") == "02/26"
    assert normalize_month_year("02/27", 12, 2026, "WTS") == ""  # still never a future date
    assert parse_month_year("10/92") == (1992, 10, None)
    assert parse_month_year("09/25") == (2025, 9, None)


def test_line_readers_agree():
    d = read_date("3800/1A 10/92 fullset")
    assert (d.month, d.year) == (10, 1992)
    assert reading_matches_line(None, 1992, "3800/1A 10/92 fullset")
    assert not reading_matches_line(None, 2092, "3800/1A 10/92 fullset")
