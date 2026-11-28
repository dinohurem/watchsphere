"""Parser audit, Nov 2026: a year written after the price ('4400000 hkd 2022', '$1,100,000hkd 2024') was
eaten as a price; 'Mar-2026' looked like an unknown reference, so the re-read job never saw the date line;
the audit did not see the year in '50TH2022'."""
from datetime import datetime

import pytest

from app.services import offer_reread as rr
from app.services import wtb_wts_service as g
from app.services.parser_audit import written_years


@pytest.mark.parametrize("line,year", [
    ("New 5980/1400G 4400000 hkd 2022", 2022),
    ("126500LN black $1,100,000hkd 2024", 2024),
    ("New 15412ba.yg.1224ba.01 rainbow 2750000 hkd 2023", 2023),
    ("5726A 2022 hkd 658000", 2022),
])
def test_year_after_price_is_read(line, year):
    assert g._read_line_date(line, 11, 2026).year == year


def test_price_behind_currency_is_still_masked():
    # 'hkd 2025' with no amount before it is a price, not a year
    assert g._read_line_date("5726A hkd 2025", 11, 2026).year is None


def test_month_name_date_is_no_reference():
    assert not g._has_reflike_token("HK$815,000  Mar-2026")
    assert not g._has_reflike_token("full set 50TH2022")
    assert g._has_reflike_token("Q357842J")


def test_reread_reads_month_name_date_on_price_line():
    w = {"ws_code": "5168G Green", "brand": "Patek Philippe", "reference": "5168G-010",
         "oem_references": ["5168G-010"], "aliases": ["5168g green"], "dial": "Green"}
    doc = {"source_text": "5168G-010 Green\nHK$815,000  Mar-2026", "ws_code": "5168G Green", "price": 815000,
           "currency": "HKD", "order_type": "sell", "created_at": datetime(2026, 11, 26),
           "whatsapp_phone": "+85251899673", "year": None}
    r = rr.reread(doc, w)
    assert r["set"]["year"] == 2026 and r["set"]["watch_month"] == 3


def test_audit_sees_year_glued_to_anniversary():
    assert written_years("🐷77451OR 50TH2022 Blue full set HKD589K") == {2022}
