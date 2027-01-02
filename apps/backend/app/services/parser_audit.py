"""Daily audit of the offers imported from WhatsApp: every new offer against its own dealer line.

Kenan found the parser bugs of 25/26 Nov 2026 by hand (wrong year, price from another line,
discount from "-4 links", ...). This runs the same checks automatically, once a day over the
offers created or updated in the last 24 hours, so a parser bug shows up within a day.

The checks are deliberately independent of the parser: they read numbers and years straight from
the raw line with their own small regexes. A parser bug therefore cannot hide itself by being
repeated here. Each check is conservative: when the line is ambiguous it does not flag.

Finding codes: PRICE_NOT_IN_LINE, YEAR_NOT_IN_LINE, YEAR_MISSING, WRONG_BLOCK,
DISCOUNT_WITHOUT_PERCENT, DISCOUNT_FROM_LINKS, CONDITION_INVALID, DUPLICATE_LINE,
WTB_FROM_SALE_LINE, DISCOUNT_BARE_MINUS, SOURCE_WITHOUT_PRICE and the per-line codes YEAR_FROM_NEIGHBOR_LINE,
MONTH_NOT_IN_LINE, MONTH_FROM_NEIGHBOR_LINE, PRICE_FROM_NEIGHBOR_LINE, PRICE_MAGNITUDE, CURRENCY_MISMATCH,
CONDITION_CONTRADICTS_LINE.

Per-line attribution: a source text of several lines is a whole dealer message with one offer per watch
line. Year, month, price, currency and condition are read from the offer's own block (the line that
carries its reference plus the continuation lines below it up to the next watch line or an empty line),
never from "anywhere in the text". See ``own_block``.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Optional

from app.services.ws_quality.dates import _NEW_MONTH_RE, expand_year, strip_arrival_dates, strip_dotted_refs
from app.services.ws_quality.headings import drop_empty_condition_headings
from app.services.ws_quality.discount import find_discount
from app.services import offer_dedupe
from app.services import offer_lifecycle as lifecycle
from app.services.parser_rev import PARSER_REV

logger = logging.getLogger(__name__)

CODES = [
    "PRICE_NOT_IN_LINE", "YEAR_NOT_IN_LINE", "YEAR_MISSING", "WRONG_BLOCK",
    "DISCOUNT_WITHOUT_PERCENT", "DISCOUNT_FROM_LINKS", "CONDITION_INVALID", "DUPLICATE_LINE",
    "WTB_FROM_SALE_LINE", "DISCOUNT_BARE_MINUS", "SOURCE_WITHOUT_PRICE",
    # per-line attribution (9 Dec 2026): a value that belongs to another watch's line of the same message,
    # or contradicts the offer's own line
    "YEAR_FROM_NEIGHBOR_LINE", "MONTH_NOT_IN_LINE", "MONTH_FROM_NEIGHBOR_LINE", "PRICE_FROM_NEIGHBOR_LINE",
    "PRICE_MAGNITUDE", "CURRENCY_MISMATCH", "CONDITION_CONTRADICTS_LINE",
]
# Counted and stored, but not emailed: too ambiguous or too many to be a daily alert.
# Stored in the report but not emailed. PRICE_NOT_IN_LINE and WRONG_BLOCK stay here until their
# false positives on production are down (27 Nov dry run: 9,012 and 16 findings, many of them
# prices on another line of the message, or "SERI 739XX" / "Naked 74prefix" taken for watch lines).
LOW_PRIORITY = {"SOURCE_WITHOUT_PRICE", "DISCOUNT_BARE_MINUS", "DUPLICATE_LINE", "PRICE_NOT_IN_LINE", "WRONG_BLOCK"}
EXAMPLES_PER_CODE = 50
STATE_KEY = "parser_audit"
CHECK_INTERVAL_SECONDS = 15 * 60
VALID_CONDITIONS = {"Unworn", "Used", None}

# --------------------------------------------------------------------------- #
# Reading numbers and years from a raw line (independent of the generator's parser)

# suffixes: 192k, 1.86m, "1.65 m" / "1.58 mhkd" (spaced m), 万 and "61w人民币" (w = 10,000 yuan)
_NUM_RE = re.compile(r"(\d[\d.,]*)(?:([kK万]|\s?[mM](?![a-zA-Z])|\s?[mM](?=(?:hkd|usd|eur|aed|cny|chf|il))|[wW](?=\s*(?:人民币|rmb|cny)))(?!a[ry]\b))?", re.I)
_CURRENCY_BEFORE = re.compile(r"(?:hk\$|hkd|usdt|usd|eur|aed|chf|gbp|cny|rmb|sgd|jpy|[$€£¥])\s*$", re.I)
_YEAR4 = re.compile(r"(?<![A-Za-z0-9$€£¥])(?<!\d[.,])((?:19|20)\d{2})(?![\d]|\s*[kKmM](?![a-zA-Z])|[.,]\d)"
                    r"|(?<![\d])((?:19|20)\d{2})[yY](?![A-Za-z])"
                    # "50TH2022": an anniversary edition glued to its year
                    r"|(?<=\d(?:st|nd|rd|th|ST|ND|RD|TH))((?:19|20)\d{2})(?!\d)"
                    # "nos2023", "new2024": the condition glued to the year
                    r"|(?:(?<=[nN][oO][sS])|(?<=[nN][eE][wW]))((?:19|20)\d{2})(?!\d)")
_DEDUCT = re.compile(r"(?<![\w.,/])-\s*(\d{1,2}(?:\.\d)?)(?![\d.,%/])|(?<![\d.,])(\d{1,2}(?:\.\d)?)\s*(links?\b|off\b)", re.I)
# "22y", "ntpt,22y", "25 Year Warranty Card", "12-year card": a card year in two digits. Not "for 24 years": a
# duration as often as a year, so the parser leaves it alone and the audit does not demand it.
# "21yHK$226,800": the year glued to the currency that follows it
_YEAR2_Y = re.compile(r"(?<![\d.])(?<!\d,)(\d{2})\s*-?\s*(?:[yY](?:[eE][aA][rR]|[rR][sS]?)?)"
                      r"(?:(?![a-zA-Z])|(?=(?:hk\$|us\$|hkd|usdt|usd|eur|aed|chf|sgd|gbp)(?![a-z])))", re.I)
# "🏷05-25", "card 11-24": month and two-digit year with a hyphen, as the parser reads them (dates._MM_YY_DASH_RE:
# years 22-27 only, so "5000-0240" or a "12-20" departure date is no year)
_MM_YY_DASH = re.compile(r"(?<![0-9A-Za-z/.\-])(?:0?[1-9]|1[0-2])-(2[2-7])(?:y|yr|year|new|nos|used|fs)?(?![0-9A-Za-z\-])", re.I)
# "2025.2", "2024.12": year and month with a dot (not "2025.5k", a price)
_YEAR_DOT_MONTH = re.compile(r"(?<![\d.,])((?:19|20)\d{2})\.(1[0-2]|0?[1-9])(?!\d)(?!\s*[kKmM](?![a-zA-Z]))")
# "Sep-25", "Aug 2025"
_MONTH_NAME_YEAR = re.compile(
    r"(?<![A-Za-z])(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s.\-/]*(\d{4}|\d{2})(?!\d)(?!st|nd|rd|th)", re.I)
# The offer's year anywhere in the line, also glued to words or dates ("Used2019", "y2025", "n2025",
# "03.2025", "2025.7", ",2025 new"), but not a thousands group ("1,2025,000"), a price ("2025k") or the
# digits of a TAG Heuer reference ("CAZ2012.BA0876"). Only used to accept the parser's year, never to
# demand one.
_ANY_YEAR4 = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)(?![.,]\d{3}(?!\d))(?!\.[A-Za-z]{2}\d)(?!\s?[kKmM](?![a-zA-Z]))")
# "25n10", "26N3": two-digit card year glued in front of the N-month (dates._YY_N_RE), October 2025
_YY_NMONTH = re.compile(r"(?<![0-9A-Za-z.,/\-])(2[3-7])[nNwW](1[0-2]|0?[1-9])(?![0-9A-Za-z])")
_YEAR_APOS = re.compile(r"['’](\d{2})(?!\d)")
# the year part must not be a price: "N6 / 84k N5" is two offers, not June 1984
# ("black,N7/26": a comma may stand in front of the N, not in front of a bare number; "邁凱倫N10/26": so may a
# Chinese word)
_MONTH_YEAR = re.compile(r"(?:(?<![A-Za-z0-9_/.])[nNwW]\s*|(?<![\w/.,]))(1[0-2]|0?[1-9])\s*/\s*(\d{4}|\d{2})(?![\d/])(?!\s*[kKmM](?![a-zA-Z]))")
_NMONTH = re.compile(r"(?<![A-Za-z0-9])[nNwW]\s*(1[0-2]|0?[1-9])(?![\d/])(?![A-Za-z]{1,4}\d{3})")
_PERCENT = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
_LINKS = re.compile(r"^\s*-?\s*links?\b", re.I)
_REMARK_PCT = re.compile(r"(\d+(?:[.,]\d+)?)\s*%\s*retail", re.I)


def number_values(token: str, suffix: Optional[str]) -> list[float]:
    """Every plausible value of a written number: 192k, 1.86m, 105.000, 126,500, 2,100,000.00."""
    mult = {"k": 1e3, "m": 1e6, "万": 1e4, "w": 1e4}.get((suffix or "").strip().lower(), 1.0)
    token = token.rstrip(".,")
    variants = [token, token.replace(",", ""), token.replace(".", "").replace(",", ""), token.replace(",", ".")]
    # numbers glued to their neighbours: "2001..17000", "n8,210000", "$715,000,2022y"
    if ".." in token:
        variants.extend(p for p in token.split("..") if p)
    parts = token.split(",")
    if len(parts) > 1 and len(parts[-1]) != 3:
        variants.append(parts[-1])
        variants.append(",".join(parts[:-1]))
        variants.append("".join(parts[:-1]))
    out: list[float] = []
    for variant in variants:
        try:
            out.append(float(variant) * mult)
        except ValueError:
            continue
    return out


def line_numbers(line: str) -> list[tuple[str, float, bool]]:
    """[(written token, one value, written with a currency/k/m marker)] for every number in the line."""
    out = []
    for m in _NUM_RE.finditer(line or ""):
        tok, suffix = m.group(1), m.group(2)
        marked = bool(suffix) or bool(_CURRENCY_BEFORE.search(line[: m.start()])) or bool(
            re.match(r"\s*(?:hk\$|hkd|usdt|usd|eur|aed|chf|gbp|[$€£])", line[m.end():], re.I))
        for v in number_values(tok, suffix):
            out.append((m.group(0), v, marked))
        if suffix:  # "57000m": also the number as written
            for v in number_values(tok, None):
                out.append((m.group(0), v, marked))
    return out


def _close(a: float, b: float, rel: float = 0.0002) -> bool:
    return abs(a - b) <= max(1.0, abs(b) * rel)


def price_in_line(price: float, line: str) -> bool:
    # "❤n5,455k": a month code, a comma, then the price (not 5,455k)
    line = re.sub(r"(?<![a-z0-9])([nw]\d{1,2}),(?=\d)", r"\1 ", line or "", flags=re.I)
    for _tok, v, _marked in line_numbers(line):
        if _close(v, price):
            return True
        # "$195" / "HKD 28.5": a bare short number meaning thousands
        if v < 1000 and _close(v * 1000, price):
            return True
    return False


def percents_in(line: str) -> list[float]:
    return [float(m.group(1).replace(",", ".")) for m in _PERCENT.finditer(line or "")]


def written_years(line: str) -> set[int]:
    """Explicit years in the line, in every notation the dealers use (2026New, 22y, N8/26, 11/2020). An
    arrival date ("🛬11/12") is a day, no year."""
    line = strip_dotted_refs(strip_arrival_dates(line))
    years: set[int] = set()
    for m in _YEAR4.finditer(line or ""):
        years.add(int(next(g for g in m.groups() if g)))
    for m in _YEAR2_Y.finditer(line or ""):
        years.add(2000 + int(m.group(1)))
    for m in _YEAR_APOS.finditer(line or ""):
        years.add(2000 + int(m.group(1)))
    for m in _YY_NMONTH.finditer(line or ""):
        years.add(2000 + int(m.group(1)))
    for m in _MONTH_YEAR.finditer(line or ""):
        y = m.group(2)
        years.add(int(y) if len(y) == 4 else expand_year(int(y)))
    for m in _YEAR_DOT_MONTH.finditer(line or ""):
        years.add(int(m.group(1)))
    for m in _MM_YY_DASH.finditer(line or ""):
        years.add(2000 + int(m.group(1)))
    for m in _MONTH_NAME_YEAR.finditer(line or ""):
        y = m.group(1)
        years.add(int(y) if len(y) == 4 else expand_year(int(y)))
    return {y for y in years if 1960 <= y <= 2035}


def year_anywhere(year: int, text: str) -> bool:
    """The offer's year stands somewhere in the text, in any spelling (see _ANY_YEAR4)."""
    return any(int(m.group(1)) == year for m in _ANY_YEAR4.finditer(text or ""))


def has_n_month(line: str) -> bool:
    """N11, W1, /N11/, "new11" (the N-month spelled out, as the parser reads it)."""
    return bool(_NMONTH.search(line or "") or _NMONTH_LIST.search(line or "") or _NEW_MONTH_RE.search((line or "").lower()))


# --------------------------------------------------------------------------- #
# Lines, blocks and watch lines

_REF_TOKEN = re.compile(r"^[A-Za-z]{0,3}\d{3,6}[A-Za-z]{0,6}(?:[-/.][A-Za-z0-9]+)*$")
_NOT_REF = re.compile(
    r"^(?:(?:19|20)\d{2}[A-Za-z]{0,4}|(?i:new|used|unworn|mint|card|year|yr|fs)(?:19|20)\d{2}[yY]?|\d{2}[yY]|[nNwW]\d{1,2}(?:/\d{2,4})?|\d{1,2}/\d{2,4}"
    # "2025.08y", "2025-08", "08.2025": a year and its month, never a reference
    r"|(?:19|20)\d{2}[./-][nNwW]?\d{1,2}[yY]?|\d{1,2}[./-](?:19|20)\d{2}[yY]?"
    # "LC100": the country the watch was delivered to
    r"|(?i:lc)\d{2,3})$")


# '250k', 'hkd250k', '1.86m', '570000usdt', 'hkd2.018M', '500Ku', '1.05musdt', '265000u': a price, never a reference
_PRICE_TOKEN = re.compile(
    r"^(?:(?:hk\$|hkd|usdt|usd|eur|aed|chf|gbp|cny|rmb)\d[\d.]*[kKmM]{0,2}|\d[\d.]*[kKmM]{1,2}(?:usdt|usd|u|hkd)?|\d[\d.]*(?:hkd|usdt|usd|eur|aed|chf|gbp|u))$",
    re.I)


def split_lines(text: str) -> list[str]:
    return (text or "").replace("\r", "").split("\n")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def ref_tokens(line: str) -> list[str]:
    """Reference-like tokens of a line (not prices, years, N-months)."""
    out = []
    line = _LABELLED_ID.sub(" ", line or "")
    for raw in re.split(r"[\s|,;:()\[\]*]+", line):
        tok = re.sub(r"^[^\w]+|[^\w]+$", "", raw)
        if len(tok) < 4 or not re.search(r"\d", tok) or _NOT_REF.match(tok):
            continue
        if "," in tok or _PRICE_TOKEN.match(tok):
            continue
        if not _REF_TOKEN.match(tok):
            continue
        if tok.isdigit() and len(tok) not in (5, 6):
            continue
        # a pure number right after a currency is a price
        pos = (line or "").find(raw)
        if tok.isdigit() and pos >= 0 and _CURRENCY_BEFORE.search(line[:pos]):
            continue
        out.append(tok)
    return out


def own_refs(order: dict) -> set[str]:
    """The offer's reference as a dealer would write it (normalised), plus its leading digits."""
    refs: set[str] = set()
    for field in ("ws_code", "reference"):
        first = (order.get(field) or "").split()
        if first:
            n = _norm(first[0])
            if len(n) >= 4:
                refs.add(n)
                lead = re.match(r"\d{5,6}", n)
                if lead:
                    refs.add(lead.group(0))
    for alias in order.get("aliases") or []:
        n = _norm(alias)
        if len(n) >= 4:
            refs.add(n)
    return refs


def mentions_ref(line: str, refs: set[str]) -> bool:
    n = _norm(line)
    return any(r in n for r in refs)


def own_lines(order: dict, lines: list[str]) -> list[int]:
    """Indexes of the lines that carry the offer: its price first, else its reference."""
    price = order.get("price")
    if price:
        idx = [i for i, ln in enumerate(lines) if price_in_line(price, ln)]
        if idx:
            return idx
    refs = own_refs(order)
    return [i for i, ln in enumerate(lines) if refs and mentions_ref(ln, refs)]


# --------------------------------------------------------------------------- #
# Findings

CONTEXT_LINES = 8


def _context(text: str, line: str, around: int = CONTEXT_LINES) -> str:
    """Up to ``around`` lines above and below the finding's line in its dealer message (the whole message when
    the line is not found), capped at 1,500 characters."""
    lines = text.split("\n")
    key = (line or "").strip()
    at = next((i for i, ln in enumerate(lines) if key and ln.strip() == key), None)
    if at is None:
        at = next((i for i, ln in enumerate(lines) if key and key[:40] in ln), None)
    part = lines if at is None else lines[max(0, at - around): at + around + 1]
    return "\n".join(part)[:1500]


def _finding(code: str, order: dict, why: str, line: str) -> dict[str, Any]:
    cond = order.get("condition")
    return {
        "code": code,
        "order_id": str(order.get("_id")),
        "ws_code": order.get("ws_code"),
        "dealer": order.get("whatsapp_phone"),
        "side": order.get("order_type"),
        "line": (line or "")[:300],
        "price": order.get("price"),
        "currency": order.get("currency"),
        "year": order.get("year"),
        "month": order.get("watch_month"),
        "condition": cond if isinstance(cond, str) or cond is None else str(cond),
        "remarks": order.get("remarks"),
        "why": why,
        # the lines around it: the line alone does not show the layout a fix has to be written against (Dec 19:
        # the Dec 17 block-list fix was tested on a hand-made message with two known blocks, the real one had one)
        "context": _context(order.get("source_text") or "", line),
        # read by an older parser: the offer's next repost reads it again (pipeline._refresh_reposts)
        "stale": order.get("parser_rev") != PARSER_REV,
    }


def _ref_year(order: dict) -> int:
    d = order.get("created_at") or datetime.utcnow()
    return d.year


def deductions(text: str) -> list[tuple[float, str]]:
    """[(number, kind)] for deduction-looking numbers; kind is 'links' ('-4links', '4 links'), 'off' ('3 off')
    or 'minus' ('-25' after something else on the line: a bare minus number, ambiguous)."""
    out = []
    src = text or ""
    for m in _DEDUCT.finditer(src):
        if m.group(1):
            line_start = src.rfind("\n", 0, m.start()) + 1
            if not src[line_start:m.start()].strip():
                continue  # a bullet or list dash at the start of the line
            kind = "links" if _LINKS.match(src[m.end():]) else "minus"
            out.append((float(m.group(1)), kind))
        else:
            out.append((float(m.group(2)), "links" if (m.group(3) or "").lower().startswith("link") else "off"))
    return out


_LABELLED_ID = re.compile(r"(?:\b(?:sku|id|stock|item|serial|invoice)\b|#)\W{0,3}[A-Za-z0-9][A-Za-z0-9\-/]*", re.I)


def has_price_like(text: str) -> bool:
    """Is there any number in the text that could be a price (not a reference, year or N-month)?"""
    cleaned = _LABELLED_ID.sub(" ", text or "")
    for tok in ref_tokens(cleaned):
        cleaned = cleaned.replace(tok, " ")
    cleaned = _YEAR4.sub(" ", cleaned)
    cleaned = _YEAR2_Y.sub(" ", cleaned)
    cleaned = _MONTH_YEAR.sub(" ", cleaned)
    cleaned = _NMONTH.sub(" ", cleaned)
    return any(v >= 1000 or (marked and v >= 100) for _t, v, marked in line_numbers(cleaned))


def check_price(order: dict, text: str, lines: list[str]) -> list[dict]:
    price = order.get("price")
    if not price or not text:
        return []
    if any(price_in_line(price, ln) for ln in lines):
        return []
    # after a discount written in the line: listed price minus a percent
    # (written with a % sign, or bare as "-4 links" / "-25": the discount checks judge which)
    pcts = percents_in(text) + [p for p, _kind in deductions(text)]
    for _tok, v, _m in line_numbers(text):
        if v >= 1000:
            for p in pcts:
                if 0 < p <= 60 and _close(v * (1 - p / 100.0), price):
                    return []
    d = find_discount(text)   # the parser's own list price minus discount ('$79000-19' = 63,990)
    if d and d.price and _close(d.price, price):
        return []
    if not has_price_like(text):
        # the price was on another line of the message and source_text does not hold it: nothing to compare
        return [_finding("SOURCE_WITHOUT_PRICE", order,
                         f"stored price {price:,.0f} {order.get('currency') or ''}, the stored text has no price", _best_line(order, lines))]
    mag = magnitude_error(price, text)
    if mag:
        return [_finding("PRICE_MAGNITUDE", order,
                         f"stored price {price:,.0f}, the line writes {mag[0]:,.0f}: off by a factor {mag[1]:g} (k/m dropped or added)",
                         _best_line(order, lines))]
    return [_finding("PRICE_NOT_IN_LINE", order,
                     f"stored price {price:,.0f} {order.get('currency') or ''} is not written in the line", _best_line(order, lines))]


def _best_line(order: dict, lines: list[str]) -> str:
    if len([ln for ln in lines if ln.strip()]) <= 1:
        return " ".join(ln.strip() for ln in lines if ln.strip())
    idx = own_lines(order, lines)
    return lines[idx[0]].strip() if idx else (lines[0] if lines else "")


def check_year(order: dict, text: str, lines: list[str]) -> list[dict]:
    multi = len([ln for ln in lines if ln.strip()]) > 1
    year = order.get("year")
    if year:
        # a multi-line text with the offer's reference on a line is judged per block by check_year_block
        if multi and own_block(order, lines):
            return []
        # written in another spelling the strict readers skip ("Used2019", "y2025", "03.2025")
        if year_anywhere(year, text):
            return []
        if multi:
            idx = own_lines(order, lines)
            if not idx:
                return []
            # the line, and everything in the text: a year may sit on the header of the block
            seen = written_years(text)
            nm = any(has_n_month(lines[i]) for i in idx)
            shown = lines[idx[0]].strip()
            own_years = set().union(*(written_years(lines[i]) for i in idx))
            if own_years and year not in own_years and year not in seen:
                return [_finding("YEAR_NOT_IN_LINE", order,
                                 f"offer year {year}, the line says {sorted(own_years)}", shown)]
            return []
        found = written_years(text)
        if found:
            if year in found:
                return []
            return [_finding("YEAR_NOT_IN_LINE", order,
                             f"offer year {year}, the line says {sorted(found)}", _best_line(order, lines))]
        # no year in the text: the generator read the warranty card on the dealer's photo
        if order.get("date_from_photo"):
            return []
        # a request takes its year from the header of the message ("need new 2026+"), the stored text is only its line
        if str(order.get("order_type") or "").lower() == "buy" and order.get("year_raw"):
            return []
        # no explicit year: N-month (new in month X) or a brand-new piece means this/last year
        ref = _ref_year(order)
        if has_n_month(text) and year in (ref, ref - 1):
            return []
        if year >= ref:
            return []
        return [_finding("YEAR_NOT_IN_LINE", order,
                         f"offer year {year}, no year written in the line", _best_line(order, lines))]
    # offer without year: the line must clearly state one
    if order.get("year_raw") or order.get("watch_month"):
        return []
    idx = own_lines(order, lines) if multi else [0]
    if not idx:
        return []
    shown = (lines[idx[0]] if multi else " ".join(lines)).strip()
    target = strip_dotted_refs(shown)  # "581.NE.2010.RW.1204": the 2010 is the reference's
    price = order.get("price")
    years = set()
    for m in _YEAR4.finditer(target):
        y = int(next(g for g in m.groups() if g))
        if price and _close(float(y), price, 0.0001):
            continue
        years.add(y)
    years = {y for y in years if 1960 <= y <= 2035}
    years |= {y for y in written_years(target) if y not in years and _YEAR2_Y.search(target)}
    # a card date in the future ("6007A 2027 NEW", "28y") is dropped by the generator on purpose
    years = {y for y in years if y <= _ref_year(order)}
    if years:
        return [_finding("YEAR_MISSING", order, f"the line says {sorted(years)}, the offer has no year", shown)]
    return []


def _section_headers(lines: list[str]) -> list[Optional[str]]:
    """'sale' / 'buy' / None for every line: the kind of the nearest header above (or on) it."""
    sale = re.compile(r"\b(wts|for sale|selling|sale list|stock list|available|in stock|offers?)\b", re.I)
    buy = re.compile(r"\b(wtb|want(?:ed)?|looking for|need(?:ed)?|buying|buyers?|requests?)\b", re.I)
    out: list[Optional[str]] = []
    current: Optional[str] = None
    for ln in lines:
        s = ln.strip()
        if s and len(s) <= 60 and not ref_tokens(s):
            a, b = bool(sale.search(s)), bool(buy.search(s))
            if a and not b:
                current = "sale"
            elif b and not a:
                current = "buy"
            elif a and b:
                current = None
        out.append(current)
    return out


# "HKretail 188500", "RRP 52000": the list price a discount line below it is taken from, no watch line
_RETAIL_LINE = re.compile(r"(?<![a-z])(?:hk|us|eu)?(?:retail|rrp|msrp|hkr|list\s*price)(?![a-z])", re.I)


def check_block(order: dict, text: str, lines: list[str]) -> list[dict]:
    if len([ln for ln in lines if ln.strip()]) < 2 or not order.get("price"):
        return []
    refs = own_refs(order)
    if not refs or not mentions_ref(text, refs):
        return []
    price_idx = [i for i, ln in enumerate(lines) if price_in_line(order["price"], ln)]
    if len(price_idx) != 1:
        return []
    i = price_idx[0]
    if mentions_ref(lines[i], refs):
        return []
    # the watch line above, inside the block (an empty line ends it)
    j = i - 1
    while j >= 0 and lines[j].strip():
        if watch_tokens(lines[j]) and not _RETAIL_LINE.search(lines[j]):  # not a date, a stock id ("🔖 17554") or a "388000 USDT" price line
            if mentions_ref(lines[j], refs):
                return []
            return [_finding("WRONG_BLOCK", order,
                             f"the price line sits under the watch line '{lines[j].strip()[:80]}', not under {order.get('ws_code')}",
                             lines[i].strip())]
        j -= 1
    return []


def _discount_code(kind: str) -> str:
    return {"links": "DISCOUNT_FROM_LINKS", "off": "DISCOUNT_WITHOUT_PERCENT"}.get(kind, "DISCOUNT_BARE_MINUS")


_BARE_MINUS_THEN_DATE = re.compile(r"(?<![\w.,/])-\s*(\d{1,2}(?:\.\d)?)\s+(?:[nNwW]\s*)?(?:1[0-2]|0?[1-9])\s*/\s*(?:\d{4}|\d{2})(?![\d/])")


def _list_price_bare_minus_date(own: str, price: Optional[float]) -> set[float]:
    """Bare minus numbers of the dealer-list form 'REF $listprice -NN 6/2026' that the offer applied as a percent:
    the stored price is a listed number less NN %. That form is a valid discount (the date after it shows the
    number is not a link count or a stray figure), so those numbers are not findings."""
    ok: set[float] = set()
    if not price:
        return ok
    nums = [v for _t, v, _m in line_numbers(own) if v >= 1000]
    for m in _BARE_MINUS_THEN_DATE.finditer(own):
        p = float(m.group(1))
        if any(_close(v * (1 - p / 100.0), price, 0.0005) for v in nums):
            ok.add(p)
    return ok


def check_discount(order: dict, text: str, lines: list[str]) -> list[dict]:
    """A deduction the dealer wrote without a percent sign ('-4links', '10 off', bare '-25') that the offer
    treats as a percent: a 'x% Retail' remark, or a price lowered by x%. Only the offer's own line counts. A
    remark whose number is not in that line is a retail comparison the system computed: not flagged."""
    price = order.get("price")
    idx = own_lines(order, lines)
    own = "\n".join(lines[i] for i in idx) if len([ln for ln in lines if ln.strip()]) > 1 and idx else text
    pcts = percents_in(own)
    deds = deductions(own)
    if not deds:
        return []
    shown = _best_line(order, lines)
    remarks = order.get("remarks") or ""
    valid_bare = _list_price_bare_minus_date(own, price)
    if valid_bare:
        deds = [(q, k) for q, k in deds if not (k == "minus" and q in valid_bare)]
        if not deds:
            return []
    for m in _REMARK_PCT.finditer(remarks):
        p = float(m.group(1).replace(",", "."))
        if any(abs(q - p) < 0.01 for q in pcts):
            continue
        for q, kind in deds:
            if abs(q - p) < 0.01:
                return [_finding(_discount_code(kind), order,
                                 f"remark '{m.group(0)}' but the line writes '{m.group(1)}' ({kind}), not '{m.group(1)}%'", shown)]
    if not price:
        return []
    # a deducted price: a listed number x (1 - p/100), where p is not written as a percent
    nums = [v for _t, v, _m in line_numbers(own) if v >= 1000]
    if not nums or any(_close(v, price) for v in nums):
        return []
    for v in nums:
        for p, kind in deds:
            if 1 <= p <= 60 and not any(abs(q - p) < 0.01 for q in pcts) and _close(v * (1 - p / 100.0), price):
                return [_finding(_discount_code(kind), order,
                                 f"price is {v:,.0f} less {p:g}%, but the line writes {p:g} ({kind}), not a percent", shown)]
    return []


def check_condition(order: dict, text: str, lines: list[str]) -> list[dict]:
    cond = order.get("condition")
    if cond in VALID_CONDITIONS:
        return []
    return [_finding("CONDITION_INVALID", order, f"condition {cond!r} is not Unworn, Used or empty", _best_line(order, lines))]


def check_wtb_from_sale(order: dict, text: str, lines: list[str]) -> list[dict]:
    if str(order.get("order_type") or "").lower() != "buy":
        return []
    nonempty = [ln for ln in lines if ln.strip()]
    refs = own_refs(order)
    sections = _section_headers(lines)
    idx = own_lines(order, lines)
    if not idx or not refs:
        return []
    i = idx[0]
    has_price = any(m[2] or m[1] >= 1000 for m in line_numbers(lines[i])
                    if not _close(m[1], 0) and not mentions_ref_token(lines[i], m[0]))
    if len(nonempty) > 1 and sections[i] == "sale" and has_price:
        return [_finding("WTB_FROM_SALE_LINE", order, "request created from a priced line under a sale header", lines[i].strip())]
    if len(nonempty) > 1 and not any(s == "buy" for s in sections) and not re.search(r"\b(wtb|want|looking|need)", text, re.I):
        priced = [ln for ln in nonempty if ref_tokens(ln) and any(m[2] for m in line_numbers(ln))]
        reflines = [ln for ln in nonempty if ref_tokens(ln)]
        if len(priced) >= 3 and len(priced) >= 0.8 * len(reflines) and has_price:
            return [_finding("WTB_FROM_SALE_LINE", order, "request created from a message that is a sale list", lines[i].strip())]
    if len(nonempty) == 1 and has_price and re.search(r"\b(wts|for sale|selling)\b", lines[i], re.I) \
            and not re.search(r"\b(wtb|want|looking|need)", lines[i], re.I):
        return [_finding("WTB_FROM_SALE_LINE", order, "request created from a line marked WTS / for sale", lines[i].strip())]
    return []


def mentions_ref_token(line: str, token: str) -> bool:
    """The number token is part of a reference written in the line (not a price)."""
    t = token.strip()
    return any(t.rstrip(".,") in rt and rt != t.rstrip(".,") for rt in ref_tokens(line))


# --------------------------------------------------------------------------- #
# Per-line attribution: the offer's own block of a multi-line message

def _nonempty(lines: list[str]) -> int:
    return len([ln for ln in lines if ln.strip()])


# dates, N-months and prices that look like a reference ("2026-12-09", "N12-2026", "2026/n9", "$140000-31%",
# "538.000hk") and must not start a new watch block
_NOISE = re.compile(
    r"(?:19|20)\d{2}[A-Za-z]?\s*[-/.]\s*[A-Za-z0-9]{1,5}|[nNwW]\d{1,2}\s*[-/.]\s*\d{2,4}|\d{1,2}\s*[-/.]\s*(?:19|20)\d{2}"
    r"|(?:hk)?[$€£¥]\s*\d[\d.,]*[kKmM]?(?:\s*-\s*\d+(?:\.\d+)?%?)?"
    r"|\d[\d.,]*\s*(?:hkd|hk|usdt|usd|aed|eur|euro|chf|gbp|rmb|cny)(?![A-Za-z])|\d[\d.,]*\s*[$€£¥](?!\s*\d)", re.I)
_WEAK_REF = re.compile(r"^\d{3}\.\d{3}$")
# "XYZ8AB 2024 USED": a capitals model code with a single digit, a watch line ref_tokens does not see
_CAPS_CODE = re.compile(r"^(?=[A-Z0-9]*\d)(?=(?:[0-9]*[A-Z]){3})(?!X?[0-9]+MM$)[A-Z][A-Z0-9]{4,9}$")
# "W11 73100", "2026 new 305100", "N12  409100-22": a price, its discount and a date under a watch line
_PRICE_NUM = re.compile(r"^\d{4,7}(?:-\d{1,2}(?:\.\d)?)?$")
_YEAR_WORD = re.compile(r"^(?:19|20)\d{2}[A-Za-z]+$")  # "2017Watch", "2024Y"
# "RM 21-01rg": too short for _REF_TOKEN
_RM_REF = re.compile(r"(?<![A-Za-z0-9])RM\s?\d{2}-\d{2}(?!\d)", re.I)


def watch_tokens(line: str) -> list[str]:
    """Reference tokens that mark a watch line: not dates, N-months, prices or a bare 'ddd.ddd' (a thousands
    price as often as a Cartier/Omega reference, so it never splits a block on its own)."""
    cleaned = _NOISE.sub(" ", line or "")
    toks = [t for t in ref_tokens(cleaned) if not _WEAK_REF.match(t) and not _YEAR_WORD.match(t)]
    toks += [t for t in (re.sub(r"^[^\w]+|[^\w]+$", "", r) for r in cleaned.split())
             if _CAPS_CODE.match(t) and not _NOT_REF.match(t) and not _PRICE_TOKEN.match(t) and t not in toks]
    toks += [m.group(0) for m in _RM_REF.finditer(cleaned) if not toks]
    # a line that is only a number ("🔖 17544", a stock id) is not a watch line of its own
    if toks and all(t.isdigit() for t in toks):
        rest = cleaned
        for t in toks:
            rest = rest.replace(t, " ")
        if not re.search(r"[A-Za-z一-鿿]", rest):
            return []
    return toks


def line_owners(lines: list[str], refs: set[str]) -> list[int]:
    """For every line the index of the watch line that owns it: -1 for a header (before the first watch
    line) or a line after an empty line. A watch line is a line with a reference-like token (or the offer's
    own reference); the lines under it up to the next watch line or empty line belong to it (a year, a
    price or a condition on the next line is the same offer)."""
    owners: list[int] = []
    current = -1
    for i, ln in enumerate(lines):
        if not ln.strip():
            current = -1
            owners.append(-1)
            continue
        if refs and mentions_ref(ln, refs):
            current = i
        elif (toks := watch_tokens(ln)) and not (
                current >= 0 and all(_PRICE_NUM.match(t) for t in toks)
                and not has_price_like("\n".join(lines[current:i]))):
            # a number under a watch line that has no price yet is that watch's price, not a new watch
            current = i
        owners.append(current)
    return owners


def own_block(order: dict, lines: list[str]) -> Optional[tuple[list[int], list[int], list[int]]]:
    """(own line indexes, sibling indexes, neutral indexes) of the offer in a multi-line text, or None when
    the offer cannot be placed (its reference is not written, e.g. the dealer wrote an alias).

    own = the watch line(s) that mention the offer's reference and their continuation lines;
    sibling = the blocks of other watch lines; neutral = headers and lines after an empty line."""
    refs = own_refs(order)
    if not refs or _nonempty(lines) < 2:
        return None
    owners = line_owners(lines, refs)
    heads = {i for i, ln in enumerate(lines) if ln.strip() and mentions_ref(ln, refs)}
    if not heads:
        return None
    own, sibling, neutral = [], [], []
    for i, o in enumerate(owners):
        if not lines[i].strip():
            continue
        if o == -1:
            neutral.append(i)
        elif o in heads:
            own.append(i)
        else:
            sibling.append(i)
    return own, sibling, neutral


_MONTHS = {m: n for n, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
# not "2024 - 1.30m": a year and a price
_YEAR_SLASH_MONTH = re.compile(r"(?<![\d.,/])(?:19|20)\d{2}\s*[/.\-]\s*(1[0-2]|0?[1-9])(?![\d/]|[.,]\d)(?!\s*[kKmM](?![a-zA-Z]))")


# "W10/W11", "N1/N10" (alternatives), but not "N8/26" (month/year, read by _MONTH_YEAR) or "N6/84k", "/N12/ 1.86m" (month/price).
# "N12/202y" is a year missing a digit: only the month counts
_NMONTH_LIST = re.compile(r"(?<![A-Za-z0-9])[nNwW]\s*(1[0-2]|0?[1-9])(?![\d])(?![A-Za-z]{1,4}\d{3})(?!\s*/\s*(?:\d{1,2}|\d{4})(?![\d]|[.,]\d|\s*[kKmM]))")
_MONTH_DASH_YEAR = re.compile(r"(?<![\d/.,-])(1[0-2]|0?[1-9])\s*-\s*(?:19|20)\d{2}(?!\d)")


def written_months(text: str) -> set[int]:
    """Explicit months in the text: N8, W11, N8/26, 11/2020, 2026/11, 2025.7, Sep-25."""
    text = strip_arrival_dates(text)
    out: set[int] = set()
    for m in _NMONTH_LIST.finditer(text or ""):
        out.add(int(m.group(1)))
    for m in _NEW_MONTH_RE.finditer((text or "").lower()):  # "new11"
        out.add(int(re.match(r"\d{1,2}", text.lower()[m.end():]).group(0)))
    for m in _YY_NMONTH.finditer(text or ""):
        out.add(int(m.group(2)))
    for m in _MONTH_DASH_YEAR.finditer(text or ""):
        out.add(int(m.group(1)))
    for m in _MONTH_YEAR.finditer(text or ""):
        out.add(int(m.group(1)))
    for m in _YEAR_DOT_MONTH.finditer(text or ""):
        out.add(int(m.group(2)))
    for m in _YEAR_SLASH_MONTH.finditer(text or ""):
        out.add(int(m.group(1)))
    for m in _MONTH_NAME_YEAR.finditer(text or ""):
        out.add(_MONTHS[m.group(0)[:3].lower()])
    return out


def _join(lines: list[str], idx: list[int]) -> str:
    return "\n".join(lines[i] for i in idx)


def _has_year(year: int, text: str) -> bool:
    return year_anywhere(year, text) or year in written_years(text)


def check_year_block(order: dict, text: str, lines: list[str]) -> list[dict]:
    """The stored year must be written in the offer's own block. A year that only appears in the block of
    another watch line is a neighbouring line's year (YEAR_FROM_NEIGHBOR_LINE); a year the own block
    contradicts is YEAR_NOT_IN_LINE. A year on a header or on a line after an empty line is fine."""
    year = order.get("year")
    if not year:
        return []
    placed = own_block(order, lines)
    if not placed:
        return []
    own, sibling, neutral = placed
    own_text, neutral_text, other = _join(lines, own), _join(lines, neutral), _join(lines, sibling)
    shown = lines[own[0]].strip()
    if _has_year(year, own_text) or _has_year(year, neutral_text):
        return []
    # "12/28🇭🇰" under "Incoming stock": the day it arrives, a card year is never in the future
    own_years = {y for y in written_years(own_text) if y <= _ref_year(order)}
    if own_years:
        return [_finding("YEAR_NOT_IN_LINE", order, f"offer year {year}, the line says {sorted(own_years)}", shown)]
    # no year on the own block: a month (N11) or a "new" piece takes the current or last year, not the neighbour's
    ref = _ref_year(order)
    if year in (ref, ref - 1) and (written_months(own_text) or _NEW_WORD.search(own_text)):
        return []
    for i in sibling:
        if _has_year(year, lines[i]):
            return [_finding("YEAR_FROM_NEIGHBOR_LINE", order,
                             f"offer year {year} is not on its own line, it is on another watch's line '{lines[i].strip()[:80]}'", shown)]
    return []


def check_month(order: dict, text: str, lines: list[str]) -> list[dict]:
    """watch_month against the month written on the offer's own block (N8, 11/2020, Sep-25 ...)."""
    month = order.get("watch_month")
    if not month:
        return []
    if _nonempty(lines) < 2:
        own_text, shown, neutral_text, other = text, text.strip(), "", ""
    else:
        placed = own_block(order, lines)
        if not placed:
            return []
        own, sibling, neutral = placed
        own_text, shown = _join(lines, own), lines[own[0]].strip()
        neutral_text, other = _join(lines, neutral), _join(lines, sibling)
    own_months = written_months(own_text)
    if own_months:
        if month in own_months or month in written_months(neutral_text):
            return []
        return [_finding("MONTH_NOT_IN_LINE", order, f"offer month {month}, the line says {sorted(own_months)}", shown)]
    if month in written_months(other) and month not in written_months(neutral_text):
        return [_finding("MONTH_FROM_NEIGHBOR_LINE", order,
                         f"offer month {month} is not on its own line, it is on another watch's line", shown)]
    return []


def _price_like(line: str) -> list[float]:
    """Numbers in the line that could be a price (not a reference, year or N-month)."""
    cleaned = _LABELLED_ID.sub(" ", line or "")
    for tok in ref_tokens(cleaned):
        cleaned = cleaned.replace(tok, " ")
    cleaned = re.sub(r"(?<![A-Za-z0-9])[A-Za-z]{1,4}\d{4,}\w*", " ", cleaned)  # W6920046, WSSA0096: a reference
    cleaned = _YEAR4.sub(" ", cleaned)
    cleaned = _YEAR2_Y.sub(" ", cleaned)
    cleaned = _MONTH_YEAR.sub(" ", cleaned)
    cleaned = _NMONTH.sub(" ", cleaned)
    return [v for _t, v, marked in line_numbers(cleaned) if v >= 1000 or (marked and v >= 100)]


def check_price_block(order: dict, text: str, lines: list[str]) -> list[dict]:
    """The stored price must be on the offer's own block. When that block carries a price of its own but
    the stored price is the one of another watch's line, the price came from the neighbouring line."""
    price = order.get("price")
    if not price or _nonempty(lines) < 2:
        return []
    placed = own_block(order, lines)
    if not placed:
        return []
    own, sibling, neutral = placed
    own_text = _join(lines, own)
    if any(price_in_line(price, lines[i]) for i in own) or any(price_in_line(price, lines[i]) for i in neutral):
        return []
    if not _price_like(own_text):
        return []  # the own block has no price: WRONG_BLOCK / SOURCE_WITHOUT_PRICE judge that
    if percents_in(text) or deductions(text):
        return []  # a discount may have produced the stored price
    for i in sibling:
        if price_in_line(price, lines[i]):
            return [_finding("PRICE_FROM_NEIGHBOR_LINE", order,
                             f"stored price {price:,.0f} is on another watch's line '{lines[i].strip()[:80]}', "
                             f"its own line writes {sorted(set(_price_like(own_text)))[:3]}", lines[own[0]].strip())]
    return []


_MAGNITUDES = (10.0, 100.0, 1000.0)


def magnitude_error(price: float, text: str) -> Optional[tuple[float, float]]:
    """(written number, factor) when the stored price is a written number times or divided by 10/100/1000
    (a k or m dropped or added). Only numbers written as a price (marker, thousands group or >= 4 digits)."""
    if not price:
        return None
    for _tok, v, marked in line_numbers(_YEAR4.sub(" ", text or "")):
        if v <= 0 or not (marked or v >= 1000):
            continue
        for f in _MAGNITUDES:
            if _close(price, v * f) or _close(price * f, v):
                return v, f
    return None


_CURRENCY_FAMILIES = (
    ("HKD", re.compile(r"(?:(?<![a-z])|(?<=\d[kKmM]))(?:hkd|hk\$)|hk\$(?=\s?\d)|(?<=\d)\s?hk(?![a-z$])|港币|港幣", re.I)),
    ("USD", re.compile(r"(?:(?<![a-z])|(?<=\d[kKmM]))(?:usdt?|us\$|u\$d|u\.s\.d)(?![a-z])|(?<![A-Za-z0-9\-/.])\d[\d,.]*[kKmM]?\s?u(?![A-Za-z0-9/-])|(?<=/)\d[\d,.]{3,}[kKmM]?\s?u(?![A-Za-z0-9/-])|美金|美元", re.I)),
    ("EUR", re.compile(r"(?<![a-z])euros?(?![a-z])|(?<![a-z])eur(?![a-z])|€", re.I)),
    ("AED", re.compile(r"(?<![a-z])aed(?![a-z])", re.I)),
    ("CHF", re.compile(r"(?<![a-z])chf(?![a-z])", re.I)),
    ("GBP", re.compile(r"(?<![a-z])gbp(?![a-z])|£", re.I)),
    ("CNY", re.compile(r"(?<![a-z])(?:cny|rmb)(?![a-z])|人民币", re.I)),
)


def written_currencies(text: str) -> set[str]:
    return {code for code, rx in _CURRENCY_FAMILIES if rx.search(text or "")}


def _own_text(order: dict, text: str, lines: list[str]) -> Optional[tuple[str, str]]:
    """(text of the offer's own block, the line to show) - the whole text for a one-line message."""
    if _nonempty(lines) < 2:
        return text, text.strip()
    placed = own_block(order, lines)
    if not placed:
        return None
    return _join(lines, placed[0]), lines[placed[0][0]].strip()


def check_currency(order: dict, text: str, lines: list[str]) -> list[dict]:
    """The stored currency against the currency written on the offer's own block. Several currencies in the
    block (a price in EUR, paid in USDT) is ambiguous and not flagged."""
    cur = (order.get("currency") or "").upper()
    if not order.get("price"):
        return []
    own = _own_text(order, text, lines)
    if not own:
        return []
    # only lines that carry a number count: "Welcome cash and Usdt" in a footer is no price currency
    written = written_currencies("\n".join(ln for ln in own[0].split("\n") if re.search(r"\d", ln)))
    if cur == "USD" and "$" in own[0]:
        return []  # "$8900 HKD69k": the dollar sign is the stored USD price
    # "💥525100 HKD" above the watch line, "💥82100 USDT" below it: the stored price is the header's
    placed = own_block(order, lines) if _nonempty(lines) >= 2 else None
    if placed and any(price_in_line(order["price"], lines[i]) and cur in written_currencies(lines[i]) for i in placed[2]):
        return []
    if len(written) == 1 and cur not in written:
        return [_finding("CURRENCY_MISMATCH", order, f"stored currency {cur or 'none'}, the line writes {sorted(written)[0]}", own[1])]
    return []


_LIKE_NEW = re.compile(r"(?:like|almost|nearly|as|looks?|99\s?%|98\s?%|95\s?%|mint)[\s-]*(?:new|brand\s*new)(?![A-Za-z])|\bnew\s*(?:condition|like|\d{2}\s?%)|\d{2}\s?%\s*_?new\b|\bnew\s*without\s*tags?", re.I)
_NEW_WORD = re.compile(
    r"(?<![A-Za-z])(?:brand\s*new|bnib|unworn|nos|new)(?![A-Za-z])"
    r"(?!\s*(?:york|paper|box|dial|strap|bracelet|card|style|model|version|gen|generation|batch|clasp|hands?|bezel|case|link|calibre|caliber|"
    r"papers|warranty|stock|arrival|arrive|price|list|dealer|buckle|band|rubber|movement|lug|serial|crown|face|edition|"
    r"design|release|launch|colou?r))", re.I)
_USED_WORD = re.compile(r"(?<![A-Za-z])(?:used|pre[\s-]?owned|second[\s-]?hand|worn)(?![A-Za-z])|二手", re.I)


def check_condition_line(order: dict, text: str, lines: list[str]) -> list[dict]:
    """Condition Unworn/Used against an explicit 'new' / 'used' on the offer's own block. A block that
    says both ('new, used strap') is ambiguous and not flagged."""
    cond = order.get("condition")
    if cond not in ("Unworn", "Used") or str(order.get("order_type") or "").lower() == "buy":
        return []  # a request's "new" is what the buyer wants, not the condition of a piece
    own = _own_text(order, text, lines)
    if not own:
        return []
    # "like new", "99% new", "almost new" is a worn piece sold as good as new: neither word
    words = _LIKE_NEW.sub(" ", drop_empty_condition_headings(own[0]))
    new, used = bool(_NEW_WORD.search(words)), bool(_USED_WORD.search(words))
    if cond == "Used" and new and _LIKE_NEW.search(own[0]):
        return []  # "2019, like new - New $800k": the dealer calls it like new, the bare "new" repeats it
    if new == used:
        return []
    if cond == "Unworn" and used:
        return [_finding("CONDITION_CONTRADICTS_LINE", order, "stored Unworn, the line says used", own[1])]
    if cond == "Used" and new:
        return [_finding("CONDITION_CONTRADICTS_LINE", order, "stored Used, the line says new", own[1])]
    return []


CHECKS = (check_price, check_year, check_year_block, check_month, check_price_block, check_currency,
          check_condition_line, check_block, check_discount, check_condition, check_wtb_from_sale)


def audit_order(order: dict) -> list[dict]:
    """Findings of one imported offer against its own source text (no database)."""
    text = order.get("source_text") or ""
    lines = split_lines(text)
    found: list[dict] = []
    for check in CHECKS:
        try:
            found.extend(check(order, text, lines))
        except Exception as exc:  # one broken check must never stop the audit
            logger.warning("parser audit: %s failed on %s: %s", check.__name__, order.get("_id"), exc)
    return found


def audit_duplicates(window: list[dict], peers: list[dict]) -> list[dict]:
    """DUPLICATE_LINE: same dealer + side + WS code + normalised line, reusing the dedupe plan."""
    in_window = {o["_id"] for o in window}
    out: list[dict] = []
    for old, keep, reason in offer_dedupe.plan(peers):
        if old["_id"] in in_window or keep["_id"] in in_window:
            if not lifecycle.line_key(old.get("source_text")):
                continue
            out.append(_finding("DUPLICATE_LINE", old,
                                f"{reason.replace('_', ' ')}: offer {keep['_id']} has the same dealer line",
                                (old.get("source_text") or "")[:300]))
    return out


def audit_orders(window: list[dict], peers: Optional[list[dict]] = None) -> list[dict]:
    findings: list[dict] = []
    for order in window:
        findings.extend(audit_order(order))
    findings.extend(audit_duplicates(window, peers if peers is not None else window))
    return findings


def summarise(findings: list[dict], per_code: int = EXAMPLES_PER_CODE) -> tuple[dict[str, int], dict[str, list[dict]]]:
    counts: dict[str, int] = {}
    examples: dict[str, list[dict]] = {}
    for f in findings:
        counts[f["code"]] = counts.get(f["code"], 0) + 1
        bucket = examples.setdefault(f["code"], [])
        if len(bucket) < per_code:
            bucket.append(f)
    return counts, examples


# --------------------------------------------------------------------------- #
# Database

_FIELDS = {
    "order_type": 1, "ws_code": 1, "reference": 1, "aliases": 1, "whatsapp_phone": 1, "source_text": 1,
    "price": 1, "currency": 1, "year": 1, "watch_month": 1, "year_raw": 1, "condition": 1, "remarks": 1,
    "created_at": 1, "updated_at": 1, "last_seen_at": 1, "date_from_photo": 1, "parser_rev": 1,
}


async def collect(since: datetime) -> tuple[list[dict], list[dict]]:
    """(offers created/updated since, all active offers of the same dealer + WS code)."""
    from app.models.order import Order, OrderStatus

    col = Order.get_motor_collection()
    base = {"status": OrderStatus.ACTIVE.value, "whatsapp_phone": {"$nin": [None, ""]},
            "source_text": {"$nin": [None, ""]}, "superseded_by": None}
    window = [o async for o in col.find(
        {**base, "$or": [{"created_at": {"$gte": since}}, {"updated_at": {"$gte": since}}]}, _FIELDS)]
    keys = {(o.get("whatsapp_phone"), o.get("ws_code")) for o in window if o.get("ws_code")}
    peers: list[dict] = []
    if keys:
        phones = sorted({k[0] for k in keys})
        codes = sorted({k[1] for k in keys})
        peers = [o async for o in col.find({**base, "whatsapp_phone": {"$in": phones}, "ws_code": {"$in": codes}}, _FIELDS)]
    return window, peers


async def run_audit(hours: float = 24, now: Optional[datetime] = None) -> dict[str, Any]:
    """Audit the offers of the last ``hours``. Read-only; returns the report as a dict."""
    return (await _audit(hours, now))[0]


async def _audit(hours: float, now: Optional[datetime]) -> tuple[dict[str, Any], list[dict]]:
    """(report, all findings: the report keeps only some examples per code)."""
    now = now or datetime.utcnow()
    since = now - timedelta(hours=hours)
    window, peers = await collect(since)
    findings = audit_orders(window, peers)
    counts, examples = summarise(findings)
    report = {"run_at": now, "since": since, "hours": hours, "checked": len(window),
            "total_findings": len(findings), "counts": counts, "examples": examples,
            "parser_rev": PARSER_REV, "stale_findings": sum(1 for f in findings if f.get("stale")),
            "stale_counts": summarise([f for f in findings if f.get("stale")], 0)[0]}
    return report, findings


async def store_report(result: dict[str, Any], trigger: str, emailed: int = 0):
    from app.models.parser_audit import ParserAuditReport

    report = ParserAuditReport(**result, trigger=trigger, emailed_to=emailed)
    await report.insert()
    return report


# --------------------------------------------------------------------------- #
# Email

def email_lines(result: dict[str, Any], per_code: int = 3) -> list[str]:
    important = sum(n for c, n in result["counts"].items() if c not in LOW_PRIORITY)
    lines = [f"{result['checked']} offers checked (last {result['hours']:g} h), {important} finding(s) "
             f"(plus {result['total_findings'] - important} low-priority ones in the full report)."]
    stale = result.get("stale_counts") or {}
    important_stale = sum(n for c, n in stale.items() if c not in LOW_PRIORITY)
    if important_stale:
        lines.append(f"{important_stale} of the {important} are on offers read by an older parser version; "
                     "they are read again on their next repost. Marked [old parser] below.")
    from app.services import audit_autofix

    autofix = result.get("autofix") or {}
    lines.extend(audit_autofix.email_lines(autofix))
    fixed = {c["order_id"] for c in autofix.get("changes", [])}
    fixed_mark = " [corrected]" if autofix.get("written") else " [would be corrected]"
    for code in CODES:
        n = result["counts"].get(code)
        if not n or code in LOW_PRIORITY:
            continue
        old = stale.get(code, 0)
        lines.append(f"{code}: {n}" + (f" ({old} old parser)" if old else ""))
        for ex in result["examples"].get(code, [])[:per_code]:
            mark = " [old parser]" if ex.get("stale") else ""
            mark += fixed_mark if ex.get("order_id") in fixed else ""
            lines.append(f"    {ex.get('ws_code')} | {ex.get('dealer')} | {ex.get('line')} | {ex.get('why')}{mark}")
            lines.extend(f"        › {cl}" for cl in email_context(ex.get("context") or "", ex.get("line") or ""))
    return lines


def email_context(context: str, line: str, around: int = 3) -> list[str]:
    """The finding's own line and up to ``around`` lines above and below it, for the email: a forwarded email
    then shows the message layout a fix has to handle (Dec 21: the line alone could not be reproduced)."""
    rows = [r for r in context.split("\n") if r.strip()]
    if len(rows) < 2:
        return []
    key = line.strip()
    at = next((i for i, r in enumerate(rows) if key and r.strip() == key), None)
    if at is None:
        at = next((i for i, r in enumerate(rows) if key and key[:40] in r), 0)
    return [r.strip()[:120] for r in rows[max(0, at - around): at + around + 1]]


async def send_email(result: dict[str, Any]) -> int:
    from html import escape

    from app.core.config import settings
    from app.models.user import User, UserRole
    from app.services.email import email_service
    from app.services.pipeline import report_recipients

    base = settings.WEB_APP_URL.rstrip("/")
    lines = email_lines(result)
    link = f"{base}/admin/approval"
    api = "GET /api/v1/admin/parser-audit/latest"
    text = "WatchSphere parser audit\n\n" + "\n".join(lines) + f"\n\nFull report: {api}\nApproval page: {link}\n"
    html = email_service._get_email_template(
        "<h2 style=\"margin:0 0 16px\">Parser audit</h2><ul>"
        + "".join(f"<li>{escape(line)}</li>" for line in lines)
        + f"</ul><p>Full report with all examples: <code>{api}</code> (admin login)</p>"
        + f"<p><a href=\"{link}\">Open the approval page</a></p>"
    )
    admins = await User.find({"role": UserRole.ADMIN.value}).to_list()
    sent = 0
    for email in report_recipients([a.email for a in admins], settings.PIPELINE_REPORT_EXTRA_RECIPIENTS):
        if await email_service._send_email(email, "WatchSphere – parser audit findings", html, text):
            sent += 1
    return sent


# --------------------------------------------------------------------------- #
# Schedule: once a day at PARSER_AUDIT_HOUR_UTC, never twice (also across restarts)

def is_due(now: datetime, last_run: Optional[datetime], hour_utc: int) -> bool:
    slot = now.replace(hour=hour_utc, minute=0, second=0, microsecond=0)
    return now >= slot and (last_run is None or last_run < slot)


async def run_scheduled(now: Optional[datetime] = None) -> Optional[dict[str, Any]]:
    """Run the daily audit when it is due. The run is claimed in the state row BEFORE it starts,
    so a restart (or a second instance) during the run does not start another one."""
    from app.core.config import settings
    from app.models.pipeline import PipelineReportState

    now = now or datetime.utcnow()
    state = await PipelineReportState.find_one({"key": STATE_KEY})
    if not is_due(now, state.last_sent_at if state else None, settings.PARSER_AUDIT_HOUR_UTC):
        return None
    if state is None:
        state = PipelineReportState(key=STATE_KEY)
    state.last_sent_at = now
    await state.save()
    result, findings = await _audit(settings.PARSER_AUDIT_HOURS, now)
    from app.services import audit_autofix

    try:
        result["autofix"] = await audit_autofix.run(findings)
    except Exception as exc:  # the audit email never depends on the correction
        logger.warning("parser audit: automatic correction failed: %s", str(exc)[:200])
        result["autofix"] = {"mode": audit_autofix.mode(), "flagged": len(findings), "changes": [], "skipped": {},
                             "written": 0, "too_many": False, "error": str(exc)[:200]}
    sent = 0
    if any(c not in LOW_PRIORITY for c in result["counts"]):
        try:
            sent = await send_email(result)
        except Exception as exc:
            logger.warning("parser audit: email failed: %s", str(exc)[:200])
    await store_report(result, "scheduled", sent)
    logger.info("parser audit: %d offers, %d findings, mailed to %d", result["checked"], result["total_findings"], sent)
    return result


async def parser_audit_loop() -> None:
    from app.core.config import settings

    if not settings.PARSER_AUDIT_ENABLED:
        logger.info("parser audit: disabled (PARSER_AUDIT_ENABLED=false)")
        return
    await asyncio.sleep(120)
    while True:
        try:
            await run_scheduled()
        except Exception as exc:
            logger.warning("parser audit failed: %s", str(exc)[:200])
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
