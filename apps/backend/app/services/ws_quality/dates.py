"""Year and month of a dealer line (rules of Kenan's full check, section 4).

* A written year always wins. An N-month / W-month gives only the month (and the year only when no
  year is written).
* Year and month are found glued to words or to each other: 2013used, 2021New, 2023fullset, 50TH2022,
  2025N12, Di25y, 12/25y, 06/23y, 2022yaer, 2021yr, "22Y 50TH".
* Month notations: 2026-9, 2026/09, Nov-2026, Nov2026, 11/2026, 11.2026, /N11/, N10/26, 10N.
  "11/2020" is month 11 of 2020, not of this year.

Pure functions, no imports from the generator. The caller masks prices first.
"""
from __future__ import annotations

import re
from datetime import datetime
from dataclasses import dataclass
from typing import Optional

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9,
    "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_NAME = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"

_YEAR4 = r"20[0-2]\d"
_YSUF = r"(?:y|yr|yrs|year|years|yaer)?"
# What follows a 2-digit "year" that is really a price or a discount: "N6/84k N5" is two offers,
# not June 1984; "N9 -15%" is a discount, not 2015.
_NOT_PRICE = r"(?!\s?(?:[km](?![a-z])|%))"

# N-month with a year: n12/22y, N9/26, n5/2026, w10/2026, N10-26. After a hyphen only a card year of
# this decade counts: "N8-10" is a range of months, not August 2010.
_N_YEAR_RE = re.compile(r"(?<![a-z0-9])([nw])\s?(0?[1-9]|1[0-2])\s?(?:[/.]\s?(" + _YEAR4 + r"|\d{2})|-\s?("
                        + _YEAR4 + r"|2\d))(?!\d)" + _NOT_PRICE)
# year glued in front of the N-month: 2025N12, 2025 n12
_YEAR_N_RE = re.compile(r"(?<![0-9])(" + _YEAR4 + r")\s?([nw])\s?(0?[1-9]|1[0-2])(?![0-9])")
# two-digit year glued in front of the N-month: "26n11" (N11 2026), only a card year of this decade
_YY_N_RE = re.compile(r"(?<![0-9a-z.,/\-])(2[3-7])([nw])(0?[1-9]|1[0-2])(?![0-9a-z])")
# 10N, 10n (month before the N); N10 / /N11/ (N before the month)
_MONTH_N_RE = re.compile(r"(?<![a-z0-9/.\-])(0?[1-9]|1[0-2])([nw])(?![a-z0-9])")
# not a Cartier-style reference: W2SA0009, W4PN0016 (letters then digits right after the "month")
_N_ONLY_RE = re.compile(r"(?<![a-z0-9])([nw])(0?[1-9]|1[0-2])(?![0-9])(?![a-z]{1,4}\d{3})")
# 2026-9, 2026/09, 2025.2, 2024.12 (year first)
_YEAR_FIRST_RE = re.compile(r"(?<![0-9a-z/.\-])(" + _YEAR4 + r")[/\-.](0?[1-9]|1[0-2])(?![0-9]|\s?(?:links?|%|pcs|x\b))"
                            + _NOT_PRICE)
# Nov-2026, Nov2026, November 26
_MONTH_NAME_RE = re.compile(r"(?<![a-z])(" + _MONTH_NAME + r")[\s.\-/]*(" + _YEAR4 + r"|\d{2})(?![0-9])" + _NOT_PRICE)
# 11/2026, 11.2026, 11-2026 (4-digit year)
# (not the tail of a day/month/year written with spaces: "02/ 12 / 2026" is a post date, not 12/2026)
# (nor a sentence end: "Limited to 7. 2024" is a 2024 piece, not July 2024)
_MM_YYYY_RE = re.compile(r"(?<![0-9a-z/.\-])(?<![0-9][/.\-]\s)(0?[1-9]|1[0-2])(?:\s?[/\-]\s?|\s?\.(?!\s))(" + _YEAR4 + r")(?![0-9])")
# 12/25y, 06/23y, 09/25 (2-digit year; "y" suffix makes it certain)
# not a size: "strap for wrist 17,5/19 cm" (Dec 14: such a size was read as a month and year)
_MM_YY_RE = re.compile(r"(?<![0-9a-z/.,\-])(?<![0-9][/.\-]\s)(0?[1-9]|1[0-2])\s?/\s?(\d{2})(?:y|yr|year|new|nos|used|fs|fullset)?(?![0-9a-z])(?!\s?(?:cm|mm|inch))")
# 09-26, 07-26 (hyphen: only a plausible card year, so that "5-10" or "12-14" stay what they are)
_MM_YY_DASH_RE = re.compile(r"(?<![0-9a-z/.\-])(0?[1-9]|1[0-2])-(2[2-7])(?:y|yr|year|new|nos|used|fs)?(?![0-9a-z\-])")
# written years: 2013used, 2021New, 50TH2022, 2022yaer, 2021yr, 2026Y. Not the digits of a TAG Heuer
# style reference: "CAZ2012.BA0876 26y" is from 2026; nor those of an Audemars Piguet one:
# "26238ST.OO.2000ST.01 blue 2024y" is from 2024, not 2000.
_YEAR4_RE = re.compile(r"(?<![0-9])(" + _YEAR4 + r")(?![0-9])(?!\.[a-z]{2}\d)(?![a-z]{2}\.\d)")
# vintage years: "3970EJ 1996", "1994y", "1992 full set" (not glued to a word: "w1990" is no year)
_YEAR19_RE = re.compile(r"(?<![0-9a-z])(19[6-9]\d)(?=(?:y|yr|yrs|year|years)(?![a-z])|[^0-9a-z]|$)")
# 22Y, 25y, Di25y, 21yr; the digits must not belong to a longer number or a date
# "50th/22y": a slash after a word is fine; "12/22y" (after a digit) is a month/year date
# "12-year card" is the card year too
_YEAR2_Y_RE = re.compile(r"(?<![0-9.\-])(?<![0-9]/)(\d{2})\s?-?(?:y|yr|yrs|yaer|year)(?![a-z])")
# "warranty till 2028 Nov", "valid until 11/2028", "exp 2027": the end of a warranty, not the card date
_UNTIL_DATE_RE = re.compile(
    r"\b(?:till|until|untill|valid\s+(?:to|till|until)|expires?|expiry|exp\.?)\s*[:.]?\s*"
    r"(?:" + _MONTH_NAME + r"[\s.\-/]*)?(?:(?:0?[1-9]|1[0-2])\s?[/.\-]\s?)?(?:" + _YEAR4 + r"|\d{2})"
    r"(?:\s?(?:y|yr|year))?(?:[\s.\-/]*" + _MONTH_NAME + r")?(?![0-9])")


# day / month / year with a four-digit year, any of / . - and optional spaces: a post date, never the card date
_FULL_DATE_RE = re.compile(
    r"(?<![0-9a-z/.\-])(?:0?[1-9]|[12]\d|3[01])\s?[/.\-]\s?(?:0?[1-9]|1[0-2])\s?[/.\-]\s?" + _YEAR4 + r"(?![0-9])")


# "date 30/11/2026", "card date: 30.11.2026", "dated 30/11/2026", "date of today (05/12/2026)": the dealer labels
# the full date as the card's date
_LABELLED_DATE_RE = re.compile(
    r"(?<![a-z])dated?(?:\s+of\s+today)?\s*[:\-(]?\s*(?:0?[1-9]|[12]\d|3[01])\s?[/.\-]\s?(0?[1-9]|1[0-2])\s?[/.\-]\s?(" + _YEAR4 + r")(?![0-9])")


@dataclass
class DateRead:
    year: Optional[int] = None
    month: Optional[int] = None
    kind: Optional[str] = None      # "n" (N-month), "w" (W-month, wood card) or "d" (plain date)
    year_written: bool = False      # the year stands in the line (not inferred from the N-month)

    @property
    def n_month(self) -> bool:
        return self.kind == "n"

    @property
    def has_month(self) -> bool:
        """A W-month (wood card) is not a card month for the condition rules."""
        return self.month is not None and self.kind != "w"


VINTAGE_FROM = 60  # two-digit years from here on are 19xx


def expand_year(yy: int, now_year: Optional[int] = None) -> int:
    """Two-digit year to four: up to next year it is this century ('02/26' = 2026); 60-99 is a vintage
    card date ('10/92' = 1992, read as 2092 and dropped as a future date until Dec 2026). Anything between
    stays a future year that the callers reject ('11/53' is a piece of a reference, not 1953)."""
    if yy > 99:
        return yy
    pivot = ((now_year or datetime.utcnow().year) + 1) % 100
    return 1900 + yy if yy >= VINTAGE_FROM and yy > pivot else 2000 + yy


def _yr(raw: str) -> int:
    return expand_year(int(raw))


def _written_year(low: str) -> Optional[int]:
    m = _YEAR4_RE.search(low) or _YEAR19_RE.search(low)
    if m:
        return int(m.group(1))
    for m in _YEAR2_Y_RE.finditer(low):
        yy = int(m.group(1))
        # "07y" is 2007 ("15300st white 07y"), "25y" is 2025
        if yy <= 35:
            return 2000 + yy
    return None


# an arrival date ("🛬11/12", "✈️ 3/1", "arrive 11/12", "ETA 20.12") is the day the watch lands, never its
# card date: "11/12" there is 11 December, not November 2012. A departure ("🛫12-20") is a travel day too.
_ARRIVAL_DATE_RE = re.compile(
    r"(?:\U0001F6EC|\U0001F6EB|\u2708\ufe0f?|(?<![a-z])(?:arriv\w*|eta|landing|landed)(?![a-z]))\s*[:\-]?\s*"
    r"(?:on\s+)?\d{1,2}\s*[/.\-]\s*\d{1,2}(?![\d/.\-])", re.I)


# "w12 101k 12/31🇭🇰", "126508 w1 489k\n1/11🇭🇰": a day next to a flag is the day the watch lands there, when the text
# already gives the card month (N12, W1). Without one, "11/24🇭🇰" can be the card date and stays.
_FLAG_DATE_RE = re.compile(r"(?<![0-9a-z/.\-])\d{1,2}\s?/\s?\d{1,2}(?=\s*[\U0001F1E6-\U0001F1FF]{2})", re.I)
_CARD_MONTH_RE = re.compile(r"(?<![a-z0-9])[nw](?:0?[1-9]|1[0-2])(?![0-9])(?![a-z]{1,4}\d{3})", re.I)


def strip_arrival_dates(text: str) -> str:
    text = _ARRIVAL_DATE_RE.sub(" ", text or "")
    return _FLAG_DATE_RE.sub(" ", text) if _CARD_MONTH_RE.search(text) else text


_COND_SLASH_YY_RE = re.compile(r"(?<![a-z])(new|nos|unworn)\s*/\s*(2\d)(?![0-9a-z/.,])")


# a dotted reference with letters in it (Hublot "581.NE.2010.RW.1204", AP "26238ST.OO.2000ST.01")
_DOTTED_REF_RE = re.compile(r"(?<![0-9a-z.])(?=[0-9a-z.]*[a-z])(?=[0-9a-z.]*[0-9])[0-9a-z]+(?:\.[0-9a-z]+){2,}(?![0-9a-z.])")


def strip_dotted_refs(text: str) -> str:
    """The text without dotted references: the 2010 of "581.NE.2010.RW.1204" is no year."""
    return re.sub(_DOTTED_REF_RE.pattern, " ", text or "", flags=re.I)


_NEW_MONTH_RE = re.compile(r"(?<![a-z])new(?=(?:0?[1-9]|1[0-2])(?![0-9]))")


def read_date(text: str, ref_month: int = 12, ref_year: int = 2099) -> DateRead:
    """Year and month of a line (prices already masked by the caller)."""
    low = _UNTIL_DATE_RE.sub(" ", strip_arrival_dates(text).lower())
    # a full date the dealer calls "date" is the card date: read it as month/year (not dropped as a post date)
    low = _LABELLED_DATE_RE.sub(lambda m: f" {int(m.group(1))}/{m.group(2)} ", low)
    # "New/26", "NOS/25": the condition and the two-digit year of the card
    low = _COND_SLASH_YY_RE.sub(lambda m: f"{m.group(1)} 20{m.group(2)} ", low)
    # "new10": the N-month spelled out ("N10", new from October)
    low = _NEW_MONTH_RE.sub("n", low)
    low = _FULL_DATE_RE.sub(" ", low)       # a post date ("02/12/2026", "02/ 12 / 2026") is no card date
    low = _DOTTED_REF_RE.sub(" ", low)      # "581.NE.2010.RW.1204 12/2026": the 2010 is the reference's
    month: Optional[int] = None
    kind: Optional[str] = None
    comp_year: Optional[int] = None

    def take(m_month: int, k: str, year: Optional[int] = None):
        nonlocal month, kind, comp_year
        month, kind, comp_year = m_month, k, year

    for rx, build in (
        (_N_YEAR_RE, lambda m: (int(m.group(2)), m.group(1), _yr(m.group(3) or m.group(4)))),
        (_YEAR_N_RE, lambda m: (int(m.group(3)), m.group(2), int(m.group(1)))),
        (_YY_N_RE, lambda m: (int(m.group(3)), m.group(2), 2000 + int(m.group(1)))),
        (_YEAR_FIRST_RE, lambda m: (int(m.group(2)), "d", int(m.group(1)))),
        (_MONTH_NAME_RE, lambda m: (_MONTHS[m.group(1)[:4] if m.group(1).startswith("sept") else m.group(1)[:3]], "d",
                                    _yr(m.group(2)))),
        (_MM_YYYY_RE, lambda m: (int(m.group(1)), "d", int(m.group(2)))),
        (_MM_YY_RE, lambda m: (int(m.group(1)), "d", _yr(m.group(2)))),
        (_MM_YY_DASH_RE, lambda m: (int(m.group(1)), "d", _yr(m.group(2)))),
        (_MONTH_N_RE, lambda m: (int(m.group(1)), m.group(2), None)),
        (_N_ONLY_RE, lambda m: (int(m.group(2)), m.group(1), None)),
    ):
        m = rx.search(low)
        if m:
            mo, k, yr = build(m)
            take(mo, "n" if k == "n" else ("w" if k == "w" else "d"), yr)
            break

    written = _written_year(low)
    year = written if written is not None else comp_year
    year_written = year is not None
    if year is None and month is not None:
        year = ref_year if month <= ref_month else ref_year - 1
    return DateRead(year=year, month=month, kind=kind, year_written=year_written)


def format_month_year(d: DateRead, ref_month: int, ref_year: int, suffix: str = "") -> str:
    """'MM/YY' when there is a month, 'YYYY' when only a year; never a date in the future."""
    if d.year is None:
        return ""
    if d.year > ref_year:
        return ""
    if d.month is not None and 1990 <= d.year <= 2099 and (d.year, d.month) <= (ref_year, ref_month):
        return f"{d.month:02d}/{d.year % 100:02d}{suffix}"
    if d.year_written:
        return f"{d.year}{suffix}"
    return ""
