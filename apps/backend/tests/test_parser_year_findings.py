"""Year findings of the parser audit, 4-5 Dec 2026 (YEAR_NOT_IN_LINE 99, YEAR_MISSING 28 in a day).

Every line here is a real dealer line from that audit. The generator side (what it reads) and the
audit side (what it may flag) are tested separately: an audit false positive is fixed in the audit,
never by making the generator agree with it.
"""
from datetime import datetime, timedelta

import pytest

from app.services import parser_audit as pa
from app.services import wtb_wts_service as svc
from tests.test_offer_lifecycle import _row, _run, odb  # noqa: F401

NOW = datetime(2026, 12, 5, 12, 0)


def date(line, mode="WTS"):
    return svc._resolve_month_year(line, mode, NOW.month, NOW.year)[1]


# --- generator: what the line says ------------------------------------------------------------- #

@pytest.mark.parametrize("line,expected", [
    # "85k N6 / 84k N5" is two offers, never June 1984; the N-month gives this year
    ("226570 black💲85k N6/84k N5.", "06/26"),
    ("226570 black 85k N6/84k N5.", "06/26"),
    ("226570 black $88k N6/87k N5.", "06/26"),
    # a discount behind the N-month is not a year (was 2015, 2021, 2011)
    ("WSSA0086\tHKD\t35,400.00\tN9\t-15%", "09/26"),
    ("WJPN0091\tHKD\t261,000.00\tN10\t-21%", "10/26"),
    ("🔥8908BR/5T/964/D00D3L N5 -39% - $346.1K HKD", "05/26"),
    # "N8-10" is a range of months, not August 2010
    ("Looking for 126508green N8-10 both tags  need cheap , HK stock", "08/26+"),
    # ... while the usual N-month years stay
    ("126710 N10-26 100k", "10/26"),
    ("126710 n12/22y 100k", "12/22"),
    ("126710 N9/2025 100k", "09/25"),
    # the year in front of a price with its currency behind it
    ("5168G blue  2025 $788000hkd", "2025"),
    ("☯ 5168G blue 2025 $788000hkd", "2025"),
    ("5168G blue 2025 $833000 new", "2025"),
    # a year glued to the price by a comma, a year in front of a bare currency label
    ("228238a blkj $$483,000,2022y", "2022"),
    ("26470OR.OO.A002CR.02.A Black Leather 2020, HKD Good Condition 263000", "2020"),
    # two-digit years before 2010
    ("5127g white 05y hkd148k", "2005"),
    ("15300ST white 07y hkd275k", "2007"),
    ("used 5712/1A-001 08Y full set 884600 HKD", "2008"),
    ("Patek Philippe 5068R coffee tray rose gold 35.6mm 12-year card 63000USDT", "2012"),
    # vintage years
    ("3970EJ $1.85M 1996", "1996"),
    ("3919R-001 1994y hkd92k", "1994"),
    ("💛 3970J white, 1992 full set - hkd 2.05m", "1992"),
    ("5060J 1999  HKD530k", "1999"),
    # the digits of a TAG Heuer reference are no year (was 2012 / 2011)
    ("🍀NEW CAZ2012.BA0876 26Y 19500HKD", "2026"),
    ("5:new CBS2011.FC6529 25y fullset 44000HKD", "2025"),
    # year and month with a dot, year first
    ("💕77451or blue 2025.2  640k", "02/25"),
    ("🍄New 5726/1A-014 Nautilus 2024.10 HKD:1055000", "10/24"),
    ("🍭77450BA  2025.9full set  710K HKD", "09/25"),
    # read before (#114), kept
    ("77451OR white 50th/22y hkd650k", "2022"),
    ("RM52-01 white ceramic blue skull 2014 $1530000U", "2014"),
    ("116519g black 2019 $275000", "2019"),
    ("35500-0001\tSep-25\tHK$12,000", "09/25"),
    # no date, and nothing invented
    ("Oyster Perpetual 36mm green 126000 full set like new 7.7k plus label", ""),
    ("126710 2025.5k", ""),
    ("Rolex 1908 white gold 2024 hkd 300k", "2024"),
    # future card dates are still dropped
    ("6007A/000G-H049 2027 2.20M HKD", ""),
    ("RM037 RG snow blk lips 28y HKD1.7m", ""),
])
def test_generator_reads_the_year_the_line_says(line, expected):
    mode = "WTB" if line.lower().startswith("looking for") else "WTS"
    assert date(line, mode) == expected


def test_whole_message_keeps_the_year_next_to_a_warranty_end_date():
    index = __import__("asyncio").run(svc.build_watch_index(
        '{"ws_code": "116519G Black", "brand": "Rolex", "model": "Daytona", "reference": "116519G", '
        '"oem_references": ["116519G"], "aliases": [], "status": "active"}'))
    msg = {"sender": "+85254341982", "timestamp": NOW, "attachments": [],
           "content": "305000 (with 2 year rolex warranty till 2028 Nov)\n116519g black 2019 $275000"}
    res = svc._process_messages_sync([msg], "WTS", index, "G", NOW.month, NOW.year, None, None)
    rows = [r for b in res.values() if isinstance(b, list) for r in b if isinstance(r, dict)]
    assert rows and {r.get("Monat/Jahr") for r in rows if r.get("WS-Code")} == {"2019"}


# --- audit: what it may flag --------------------------------------------------------------------- #

def offer(text, **kw):
    base = {"_id": "o1", "order_type": "sell", "ws_code": "126710BLRO", "reference": "126710BLRO",
            "whatsapp_phone": "+85212345678", "source_text": text, "price": None, "currency": "HKD",
            "year": None, "watch_month": None, "condition": None, "remarks": None,
            "created_at": NOW - timedelta(hours=2)}
    base.update(kw)
    return base


def year_codes(o):
    return [f["code"] for f in pa.check_year(o, o["source_text"], pa.split_lines(o["source_text"]))]


@pytest.mark.parametrize("line,year,month", [
    ("💕77451or blue 2025.2  640k", 2025, 2),
    ("💕77451or blue 2025.2  640k", 2025, None),
    ("26331OR Blue Full Gold $656,000hkd Used2019", 2019, None),
    ("🔹126710blro jub y2019 $160,000", 2019, None),
    ("🔴 26715st ice blue n2025 500k hkd", 2025, None),
    ("116518ln yml nfc2020 hkd354k", 2020, None),
    ("15468BA2023 Full Set Full💰223000 USDT", 2023, None),
    ("5227R-001 04.2023 used HKD 240,000", 2023, 4),
    ("5740/1G 7.2025 $2,080,000", 2025, 7),
    ("🆕 5160/500R-001,2025 new - hkd 1.25m", 2025, None),
    ("7006T/000G-B913,2025-8,HKD:339K", 2025, 8),
    ("P.p 6102p 2022,2023 320k", 2022, None),
    ("35500-0001\tSep-25\tHK$12,000", 2025, 9),
    ("Patek Philippe 5236P-010 Platinum Salmon Perpetual Calendar 25 Year Warranty Card.96000USD", 2025, None),
    ("Patek Philippe 5068R coffee tray rose gold 35.6mm 12-year card 63000USDT", 2012, None),
])
def test_audit_accepts_years_in_every_spelling(line, year, month):
    assert year_codes(offer(line, year=year, watch_month=month)) == []


@pytest.mark.parametrize("line,year", [
    ("226570 black💲85k N6/84k N5.", 1984),          # the bug itself stays visible
    ("🍀NEW CAZ2012.BA0876 26Y 19500HKD", 2012),      # reference digits taken for the year
    ("126710 2024 100k", 2019),                        # another year than the line's
    ("126710 hkd 2025k", 2025),                        # a price, not a year
])
def test_audit_still_flags_wrong_years(line, year):
    assert year_codes(offer(line, year=year)) == ["YEAR_NOT_IN_LINE"]


def test_audit_trusts_a_date_read_off_the_photo():
    line = "Oyster Perpetual 36mm green 126000 full set like new 7.7k plus label"
    assert year_codes(offer(line, year=2025, watch_month=6)) == ["YEAR_NOT_IN_LINE"]
    assert year_codes(offer(line, year=2025, watch_month=6, date_from_photo=True)) == []


@pytest.mark.parametrize("line", [
    "6007A/000G-H049 2027 2.20M HKD",
    "💐\t5167A Black  2028 HKD 560K",
    "RM037 RG snow blk lips 28y HKD1.7m",
    "6002r 1/2027 4.65m usdt",
    # "for 24 years" is a duration as often as a card year: not demanded
    "Audemars Piguet 26420ST.OO.A828CR.01 smoked brown complete set for 24 years..31100USD",
])
def test_audit_does_not_demand_a_future_or_ambiguous_year(line):
    assert year_codes(offer(line)) == []


@pytest.mark.parametrize("line,years", [
    ("5127g white 05y hkd148k", "[2005]"),
    ("3970EJ $1.85M 1996", "[1996]"),
    ("5168G blue  2025 $788000hkd", "[2025]"),
])
def test_audit_demands_the_years_the_generator_now_reads(line, years):
    found = pa.check_year(offer(line), line, pa.split_lines(line))
    assert [f["code"] for f in found] == ["YEAR_MISSING"] and years in found[0]["why"]


# --- photo dates are recorded on the offer ------------------------------------------------------ #

@pytest.mark.asyncio
async def test_import_records_a_date_from_the_photo(odb):  # noqa: F811
    from app.models.order import Order

    row = _row(month_year="06/25", text="126610LN full set like new 7.7k plus label")
    row["_import"]["date_from_photo"] = True
    other = _row(month_year="2024", text="126610LN 2024 99k hkd", phone="+85287654321")
    await _run([row, other], guard=False)
    by_phone = {o.whatsapp_phone: o async for o in Order.find_all()}
    assert by_phone["+85212345678"].date_from_photo is True
    assert by_phone["+85212345678"].year == 2025 and by_phone["+85212345678"].watch_month == 6
    assert by_phone["+85287654321"].date_from_photo is False


@pytest.mark.asyncio
async def test_image_pass_marks_the_dates_it_reads(monkeypatch):
    import app.services.vision_matching as vm

    async def card(client, text, images, ws_code):
        return {"month_year": "06/25", "confidence": 90, "source": "card"}

    monkeypatch.setattr(vm, "create_client", lambda: object())
    monkeypatch.setattr(svc, "extract_missing_month_year", card)
    monkeypatch.setattr(svc, "message_images", lambda attachments, media: ["data:image/jpeg;base64,AA"])

    async def report(*a, **k):
        return None

    matched = [{"WS-Code": "126000 Green", "Monat/Jahr": "", "_attachments": ["IMG-1.jpg"],
                "Original Text": "Oyster Perpetual 36mm green 126000 full set like new 7.7k plus label"},
               {"WS-Code": "126334", "Monat/Jahr": "2020", "_attachments": ["IMG-2.jpg"]}]
    _, _, enriched = await svc._image_analysis_pass(matched, [], {}, {"IMG-1.jpg": b"x"}, report)
    assert enriched == 1
    assert matched[0]["Monat/Jahr"] == "06/25" and matched[0]["_date_from_photo"] is True
    assert "_date_from_photo" not in matched[1]
    assert "_date_from_photo" not in svc._rows_to_csv(matched)


@pytest.mark.parametrize("line,expected", [
    ("W4PN0016 $68,500 2026/N12 -15%", (2026, 12)),
    ("W2sa0009\n2026/n11 -17%", (2026, 11)),
    ("W2SA0009 W11 hkd 40k", (2026, 11)),
    ("126710 W10 100k", (2026, 10)),
    ("126710 n12new 100k", (2026, 12)),
])
def test_cartier_w_reference_is_not_a_wood_card_month(line, expected):
    from app.services import wtb_wts_service as svc

    d = svc._read_line_date(line, 12, 2026)
    assert (d.year, d.month) == expected
