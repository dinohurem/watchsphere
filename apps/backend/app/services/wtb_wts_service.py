import asyncio
import re
import csv
import io
import json
import functools
import logging
from concurrent.futures.process import BrokenProcessPool
from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import Optional
from app.models.watch import Watch
from app.services.ai_cache import AnswerCache
from app.services.vision_matching import (
    cache_stats as vision_cache_stats,
    disambiguate_variant,
    extract_attachment_names,
    extract_missing_month_year,
    gather_limited,
    message_images,
    strip_attachment_markers,
)
from app.services import remark_rules
from app.services.ws_quality.classify import WTB_WORDS, is_advert, split_sections
from app.services.ws_quality.dates import DateRead, expand_year, format_month_year, read_date
from app.services.ws_quality.discount import find_discount, lone_discount
from app.services.ws_quality.headings import drop_empty_condition_headings
from app.services.ws_quality import discount as ws_discount, normalize as ws_normalize, prices as ws_prices
from app.services.ws_quality.evidence import currency_guessed, names_watch, watch_forms
from app.services.ws_quality.normalize import clean as _ws_clean
from app.services.ws_quality.prices import _dollar_currency, mask_references, message_currency, parse_price
from app.services.ws_quality.wtb import parse_wtb_line
from rapidfuzz import fuzz, process

logger = logging.getLogger(__name__)

# Phone prefix to country code mapping
PHONE_PREFIX_TO_COUNTRY = {
    "1": "US",
    "7": "RU",
    "20": "EG",
    "27": "ZA",
    "30": "GR",
    "31": "NL",
    "32": "BE",
    "33": "FR",
    "34": "ES",
    "36": "HU",
    "39": "IT",
    "40": "RO",
    "41": "CH",
    "43": "AT",
    "44": "UK",
    "45": "DK",
    "46": "SE",
    "47": "NO",
    "48": "PL",
    "49": "DE",
    "51": "PE",
    "52": "MX",
    "53": "CU",
    "54": "AR",
    "55": "BR",
    "56": "CL",
    "57": "CO",
    "58": "VE",
    "60": "MY",
    "61": "AU",
    "62": "ID",
    "63": "PH",
    "64": "NZ",
    "65": "SG",
    "66": "TH",
    "81": "JP",
    "82": "KR",
    "84": "VN",
    "86": "CN",
    "90": "TR",
    "91": "IN",
    "92": "PK",
    "93": "AF",
    "94": "LK",
    "95": "MM",
    "98": "IR",
    "212": "MA",
    "213": "DZ",
    "216": "TN",
    "218": "LY",
    "220": "GM",
    "221": "SN",
    "234": "NG",
    "254": "KE",
    "255": "TZ",
    "256": "UG",
    "260": "ZM",
    "263": "ZW",
    "351": "PT",
    "352": "LU",
    "353": "IE",
    "354": "IS",
    "356": "MT",
    "358": "FI",
    "370": "LT",
    "371": "LV",
    "372": "EE",
    "380": "UA",
    "381": "RS",
    "385": "HR",
    "386": "SI",
    "420": "CZ",
    "421": "SK",
    "852": "HK",
    "853": "MO",
    "855": "KH",
    "856": "LA",
    "880": "BD",
    "886": "TW",
    "960": "MV",
    "961": "LB",
    "962": "JO",
    "963": "SY",
    "964": "IQ",
    "965": "KW",
    "966": "SA",
    "967": "YE",
    "968": "OM",
    "970": "PS",
    "971": "AE",
    "972": "IL",
    "973": "BH",
    "974": "QA",
    "975": "BT",
    "976": "MN",
    "977": "NP",
    "992": "TJ",
    "993": "TM",
    "994": "AZ",
    "995": "GE",
    "996": "KG",
    "998": "UZ",
}

HKD_DEFAULT_COUNTRIES = {"HK", "CN", "MO", "SG"}
EUR_DEFAULT_COUNTRIES = {
    # Eurozone
    "DE", "FR", "IT", "ES", "NL", "BE", "AT", "PT", "IE", "FI", "GR", "LU",
    "SK", "SI", "EE", "LV", "LT", "MT", "CY", "HR",
}
GBP_DEFAULT_COUNTRIES = {"UK", "GB"}
CHF_DEFAULT_COUNTRIES = {"CH"}


def _default_currency_for_country(sender_country: Optional[str]) -> str:
    """Pick the default currency for a bare price when sender country is known.
    Falls back to USD when country is unknown or not in any mapping."""
    if not sender_country:
        return "USD"
    c = sender_country.upper()
    if c in HKD_DEFAULT_COUNTRIES:
        return "HKD"
    if c in EUR_DEFAULT_COUNTRIES:
        return "EUR"
    if c in GBP_DEFAULT_COUNTRIES:
        return "GBP"
    if c in CHF_DEFAULT_COUNTRIES:
        return "CHF"
    return "USD"


WTS_LOCATION_PATTERNS = {
    "HK": [r"\bin\s+hk\b", r"\bhk\s+deal\b", r"\bwatch\s+in\s+hk\b", r"\bhong\s+kong\b", r"\blocated?\s+(?:in\s+)?hk\b"],
    "US": [r"\bin\s+(?:us|usa)\b", r"\bwatch\s+in\s+(?:us|usa)\b", r"\blocated?\s+(?:in\s+)?(?:us|usa)\b", r"\bunited\s+states\b"],
    "UK": [r"\bin\s+uk\b", r"\bwatch\s+in\s+uk\b", r"\blocated?\s+(?:in\s+)?uk\b", r"\bengland\b", r"\bunited\s+kingdom\b"],
    "DE": [r"\bin\s+(?:de|germany)\b", r"\bwatch\s+in\s+(?:de|germany)\b", r"\blocated?\s+(?:in\s+)?(?:de|germany)\b", r"\bdeutschland\b"],
    "CH": [r"\bin\s+(?:ch|switzerland)\b", r"\bwatch\s+in\s+(?:ch|switzerland)\b", r"\bswiss\b"],
    "AE": [r"\bin\s+(?:uae|dubai)\b", r"\bwatch\s+in\s+(?:uae|dubai)\b", r"\bemirates\b", r"\babu\s+dhabi\b"],
    "SG": [r"\bin\s+(?:sg|singapore)\b", r"\bwatch\s+in\s+(?:sg|singapore)\b"],
    "JP": [r"\bin\s+(?:jp|japan)\b", r"\bwatch\s+in\s+(?:jp|japan)\b"],
    "NL": [r"\bin\s+(?:nl|netherlands|holland)\b"],
    "IT": [r"\bin\s+(?:it|italy)\b", r"\bitalia\b"],
    "FR": [r"\bin\s+(?:fr|france)\b"],
    "AU": [r"\bin\s+(?:au|australia)\b"],
    "CA": [r"\bin\s+(?:ca|canada)\b"],
}

WTS_CONDITIONS = {
    "brand new": "Unworn", "bnib": "Unworn", "b.n.i.b": "Unworn",
    "fresh": "Unworn", "unworn": "Unworn", "un-worn": "Unworn",
    "stickered": "Unworn", "sealed": "Unworn", "unsized": "Unworn",
    "new": "Unworn", "nos": "Unworn",
    "like new": "Used",
    "retail ready": "Retail Ready",
    "handling marks": "Handling Marks", "handling mark": "Handling Marks",
    "polished": "Polished",
    "used": "Used", "worn": "Used", "pre-owned": "Used", "preowned": "Used",
}

WTB_CONDITIONS = {
    "unworn": "Only Unworn", "new": "Only Unworn", "only unworn": "Only Unworn", "unworn only": "Only Unworn",
    "used": "Can be Used", "can be used": "Can be Used", "used ok": "Can be Used", "used fine": "Can be Used",
}

WTS_KEYWORDS = ["wts", "want to sell", "for sale", "selling", "fs", "stock list", "stocklist", "price list", "pricelist"]
# Buy-request wording: the regex alternation of ws_quality.classify (wtb, want to buy, looking (for), lf, ltb,
# ntq, need, suche, cerco, sold order, ...). Post type is decided per section by split_sections(); this stays
# exported for callers that want the keyword set.
WTB_KEYWORDS = WTB_WORDS

# Patterns that skip the ENTIRE message (structural markers — deleted, system).
SKIP_PATTERNS = [
    r'diese nachricht wurde gel[öo]scht',
    r'this message was deleted',
    r'you deleted this message',
]

# Media markers — only cause skip when they make up the ENTIRE message
# (i.e. a media-only message with no listing content). If these appear
# alongside watch data they should be stripped, not skipped.
MEDIA_MARKERS = [
    r'bild weggelassen',
    r'video weggelassen',
    r'<media omitted>',
    r'media omitted',
    r'sticker weggelassen',
    r'audio weggelassen',
    r'dokument weggelassen',
    r'gif weggelassen',
    r'kontaktkarte weggelassen',
    r'standort weggelassen',
    r'image omitted',
]
_MEDIA_RE = re.compile('|'.join(MEDIA_MARKERS), re.IGNORECASE)

# Whole-message SOLD markers: messages that are purely a SOLD notification.
# A single-line message ending with "SOLD" / "- SOLD" is a status change.
# But "SOLD" appearing on one line inside a stock list shouldn't skip the
# whole list — that line is handled separately in parse_stock_list.
_SOLD_ONLY_RE = re.compile(r'^\s*[\w/\-\s\u0080-\uffff\*🏷️]*\s*-?\s*sold\s*$', re.IGNORECASE)

# Compiled regex for structural skip detection (case-insensitive)
_SKIP_RE = re.compile('|'.join(SKIP_PATTERNS), re.IGNORECASE)

# Remarks (generator spec §6, appendix A). The editable source of truth is the
# RemarkRule collection (admin panel), loaded at every run; this map mirrors the
# built-in defaults for callers that only need the trigger → remark lookup.
REMARKS_MAP = {
    trigger: remark
    for remark, _category, _mode, triggers in remark_rules.DEFAULT_REMARK_RULES
    for trigger in triggers
}

# Config used by normalize_remarks during a run (set by process_generation from
# the database; None = built-in defaults).
_ACTIVE_REMARK_CONFIG: Optional["remark_rules.RemarkConfig"] = None


# Brand abbreviation/nickname mapping (lowercase -> canonical brand name)
BRAND_ALIASES = {
    "pp": "Patek Philippe",
    "patek": "Patek Philippe",
    "patek philippe": "Patek Philippe",
    "ap": "Audemars Piguet",
    "audemars piguet": "Audemars Piguet",
    "audemars": "Audemars Piguet",
    "rm": "Richard Mille",
    "richard mille": "Richard Mille",
    "richard miller": "Richard Mille",
    "fpj": "F.P. Journe",
    "f.p. journe": "F.P. Journe",
    "f.p.journe": "F.P. Journe",
    "fp journe": "F.P. Journe",
    "rolex": "Rolex",
    "omega": "Omega",
    "cartier": "Cartier",
    "hublot": "Hublot",
    "jlc": "Jaeger-LeCoultre",
    "jaeger-lecoultre": "Jaeger-LeCoultre",
    "jaeger lecoultre": "Jaeger-LeCoultre",
    "vc": "Vacheron Constantin",
    "vacheron": "Vacheron Constantin",
    "vacheron constantin": "Vacheron Constantin",
    "iwc": "IWC",
    "breitling": "Breitling",
    "tudor": "Tudor",
    "panerai": "Panerai",
    "tag heuer": "Tag Heuer",
    "tag": "Tag Heuer",
    "lange": "A. Lange & Sohne",
    "a. lange": "A. Lange & Sohne",
    "a. lange & sohne": "A. Lange & Sohne",
    "chopard": "Chopard",
    "gp": "Girard-Perregaux",
    "girard-perregaux": "Girard-Perregaux",
    "zenith": "Zenith",
    "blancpain": "Blancpain",
    "bp": "Blancpain",
    "mb&f": "MB&F",
    "mbf": "MB&F",
    "moser": "H. Moser & Cie",
    "h. moser": "H. Moser & Cie",
    "breguet": "Breguet",
    "piaget": "Piaget",
    "franck muller": "Franck Muller",
    "fm": "Franck Muller",
}

# Common dealer abbreviations for watch descriptors
# Maps abbreviation -> canonical name used in ws_codes
WATCH_DESCRIPTOR_ALIASES = {
    "jub": "Jubilee",
    "jubilee": "Jubilee",
    "oys": "Oyster",
    "oyster": "Oyster",
    "wim": "Wimbledon",
    "wimbledon": "Wimbledon",
    "gnrn": "Green/Black",  # Sprite GMT
    "grnr": "Green/Black",  # Sprite GMT (alt spelling)
    "blnr": "Blue/Black",   # Batman GMT
    "blro": "Blue/Red",     # Pepsi GMT
    "vtnr": "Green/Black",  # Destro GMT
    "chnr": "Chocolate/Black",  # Root Beer GMT
    "rom": "Roman",
    "roma": "Roman",
    "roman": "Roman",
    "choc": "Chocolate",
    "choco": "Chocolate",
    "cho": "Chocolate",
    "chocolate": "Chocolate",
    "yml": "YML",            # Yellow dial
    "pn": "Paul Newman",
    "paul newman": "Paul Newman",
    "tbr": "Tiger",          # Tiger bracelet
    "sundust": "Sundust",
    "sun": "Sundust",
    "tiff": "Tiffany",
    "tiffany": "Tiffany",
    "sodalite": "Sodalite",
    "turqoise": "Turquoise",
    "turquoise": "Turquoise",
    "pistachio": "Pistachio",
    "ice blue": "Ice Blue",
    # Color abbreviations commonly used in stock lists
    "blk": "Black",
    "bik": "Black",          # "BIk": capital I typed for l
    "black": "Black",
    "sliver": "Silver",      # real dealer typos (Dec 2026): the AI read all of them correctly
    "silvr": "Silver",
    "oynx": "Onyx",
    "pis": "Pistachio",
    "pista": "Pistachio",
    "rome": "Roman",
    "wht": "White",
    "white": "White",
    "blu": "Blue",
    "blue": "Blue",
    "grn": "Green",
    "green": "Green",
    "grey": "Grey",
    "gray": "Grey",
    "red": "Red",
    "pink": "Pink",
    "purple": "Purple",
    "champ": "Champagne",
    "champagne": "Champagne",
    "gold": "Gold",
    "silver": "Silver",
    "slate": "Slate",
    "brown": "Brown",
    "lavender": "Lavender",
    "mete": "Meteorite",
    "meteorite": "Meteorite",
    "onyx": "Onyx",
    "pave": "Paved",
    "paved": "Paved",
    # Additional abbreviations found in dealer messages
    "bk": "Black",       # "228238a bk" = Black variant
    "wh": "White",
    "omb": "Ombre",
    "motif": "Fluted",   # dealer "motif" = catalog "fluted"
    "fluted": "Fluted",
    "ombre": "Ombre",    # "228239 ombré blue" — accent-stripped version
    "ombrè": "Ombre",
    "ombré": "Ombre",
    "bright": "Bright",
    "rainbow": "Rainbow",
    "ice": "Ice Blue",   # "228396A ice blue" — "ice" alone implies Ice Blue
    "mop": "MOP",        # Mother of Pearl
    "ruby": "Ruby",
    "sapphire": "Sapphire",
    # --- Multilingual color names -----------------------------------------
    # So "126334 Blau" (DE) or "126334 azul" (ES) match the same watch as
    # "126334 Blue" without requiring a per-locale alias in the catalog.
    # German
    "schwarz": "Black",
    "weiss": "White",
    "weiß": "White",
    "blau": "Blue",
    "grün": "Green",
    "gruen": "Green",
    "rot": "Red",
    "grau": "Grey",
    "braun": "Brown",
    "silber": "Silver",
    "römisch": "Roman",
    "roemisch": "Roman",
    # Spanish
    "negro": "Black",
    "blanco": "White",
    "azul": "Blue",
    "verde": "Green",  # also Italian
    "rojo": "Red",
    "gris": "Grey",  # also French
    "marron": "Brown",  # also French
    "marrón": "Brown",
    "plata": "Silver",
    "plateado": "Silver",
    "dorado": "Gold",
    "romano": "Roman",  # also Italian
    # French
    "noir": "Black",
    "blanc": "White",
    "bleu": "Blue",
    "vert": "Green",
    "rouge": "Red",
    "argent": "Silver",
    "romain": "Roman",
    # Italian
    "nero": "Black",
    "bianco": "White",
    # "blu" already mapped to Blue above
    # "verde" already mapped above
    "rosso": "Red",
    "grigio": "Grey",
    "marrone": "Brown",
    "argento": "Silver",
    # Bosnian / Croatian / Serbian
    "crna": "Black",
    "crno": "Black",
    "bijela": "White",
    "bijelo": "White",
    "bela": "White",
    "belo": "White",
    "plava": "Blue",
    "plavo": "Blue",
    "zelena": "Green",
    "zeleno": "Green",
    "crvena": "Red",
    "crveno": "Red",
    "siva": "Grey",
    "sivo": "Grey",
    "smeđa": "Brown",
    "smedja": "Brown",
    "srebrna": "Silver",
    "srebrno": "Silver",
    "zlatna": "Gold",
    "zlatno": "Gold",
    "roza": "Pink",
}

CSV_HEADERS = [
    "Nachrichten Art",
    "Marke",
    "WS-Code",
    "Monat/Jahr",
    "Standort",
    "Zustand",
    "Bemerkungen",
    "Preis",
    "Nummer",
    "Gruppe",
    "Nachricht gepostet am",
]

# Minimum price thresholds by brand (in USD equivalent).
# Prices below these values are likely parsing errors (ref or year captured as price).
BRAND_MIN_PRICES = {
    "Rolex": 3000,
    "Patek Philippe": 8000,
    "Audemars Piguet": 5000,
    "Richard Mille": 30000,
    "F.P. Journe": 15000,
    "A. Lange & Sohne": 8000,
    "Vacheron Constantin": 5000,
    "Omega": 1000,
    "Cartier": 1000,
    "Hublot": 2000,
    "Jaeger-LeCoultre": 2000,
    "IWC": 1500,
    "Breitling": 1000,
    "Tudor": 1000,
    "Panerai": 1500,
    "Tag Heuer": 500,
    "Chopard": 2000,
    "Girard-Perregaux": 2000,
    "Zenith": 1500,
    "Blancpain": 3000,
    "MB&F": 20000,
    "H. Moser & Cie": 5000,
    "Breguet": 3000,
    "Piaget": 2000,
    "Franck Muller": 2000,
}
DEFAULT_MIN_PRICE = 500  # Fallback for unknown brands


def validate_price(price_str: Optional[str], brand: Optional[str] = None) -> tuple[bool, Optional[str]]:
    """Validate that a parsed price is reasonable for the brand.
    Returns (is_valid, reason) - if not valid, reason explains why."""
    if not price_str:
        return True, None
    try:
        numeric = float(price_str.replace(",", ""))
    except (ValueError, TypeError):
        return True, None

    if numeric <= 0:
        return False, "Price is zero or negative"

    # Check if price looks like a year (2017-2029)
    if 2010 <= numeric <= 2035:
        return False, f"Price {int(numeric)} looks like a year"

    # Check if price looks like a reference number (4-6 digit number matching common ref patterns)
    price_int = int(numeric)
    if 1000 <= price_int <= 999999 and brand:
        # Common reference number ranges for specific brands
        ref_ranges = {
            "Rolex": (100000, 300000),  # e.g., 126610, 228235
            "Patek Philippe": (3000, 8000),  # e.g., 5711, 5968
            "Audemars Piguet": (10000, 80000),  # e.g., 15500, 26240
        }
        if brand in ref_ranges:
            low, high = ref_ranges[brand]
            if low <= price_int <= high and numeric == price_int:
                # This could be a ref number being parsed as price
                # Only flag if there's no k/m suffix (raw integer)
                pass  # Will be caught by min price check below

    # Check against brand minimum
    min_price = BRAND_MIN_PRICES.get(brand, DEFAULT_MIN_PRICE) if brand else DEFAULT_MIN_PRICE
    if numeric < min_price:
        return False, f"Price {price_str} below minimum {min_price} for {brand or 'unknown brand'}"

    return True, None


def extract_phone_number(sender: str) -> Optional[str]:
    """Extract phone number from WhatsApp sender string.
    Handles formats like: '+852 5203 4944 WS', '+852 6547 2648', '+49 170 1234567'.
    Returns the full phone number with + prefix, or None if sender is a contact name."""
    sender = _normalize_hyphens(_INVISIBLE_CHARS_RE.sub('', (sender or '').replace('\xa0', ' ')))
    # First try to extract a phone pattern from the sender string
    # This handles cases like "+852 5203 4944 WS" where there's a suffix
    m = re.match(r'(\+[\d\s\-\(\)]{7,20})', sender.strip())
    if m:
        cleaned = re.sub(r'[\s\-\(\)]', '', m.group(1))
        if re.match(r'^\+\d{7,15}$', cleaned):
            return cleaned
    # Fallback: try cleaning the whole string
    cleaned = re.sub(r'[\s\-\(\)]', '', sender.strip())
    if re.match(r'^\+\d{7,15}$', cleaned):
        return cleaned
    return None


def get_country_from_phone(phone: str) -> Optional[str]:
    """Derive country code from phone number prefix.
    Tries longest prefix first for correct matching (e.g., +852 before +8)."""
    if not phone or not phone.startswith('+'):
        return None
    digits = phone[1:]
    for length in (3, 2, 1):
        prefix = digits[:length]
        if prefix in PHONE_PREFIX_TO_COUNTRY:
            return PHONE_PREFIX_TO_COUNTRY[prefix]
    return None


# Invisible Unicode characters WhatsApp exports sometimes prefix to lines
# (LRM, RLM, LTR/RTL embedding, zero-width joiners, BOM, etc.). These must
# be stripped before regex matching or lines get mis-classified as
# continuations and messages get merged together.
# Extended set (same as ws_quality.normalize): also U+180E (Mongolian vowel separator, the most frequent one),
# U+034F, U+00AD, U+061C, the bidi isolates U+2066-2069 and the Hangul/Khmer fillers that broadcast tools insert
# inside references and prices. Variation selectors (U+FE0E/F) stay: they are part of emoji, not noise.
_INVISIBLE_CHARS_RE = re.compile(
    r'[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\xa0'
    r'\u180e\u034f\u00ad\u061c\u115f\u1160\u17b4\u17b5\u3164\uffa0]'
)


# Hyphen look-alikes (U+2010 hyphen, U+2011 non-breaking hyphen, U+2012 figure
# dash, U+2013 en dash, U+2212 minus) — "+81 70‑9138‑7979" uses U+2011.
_HYPHENS_RE = re.compile(r'[\u2010\u2011\u2012\u2013\u2212\ufe63\uff0d]')


_SPACE_TABLE = {c: " " for c in (0x00A0, 0x202F, 0x2009, 0x2007, 0x2002, 0x2003, 0x3000)}


def _normalize_hyphens(s: str) -> str:
    return _HYPHENS_RE.sub('-', s)


def _strip_invisible(s: str) -> str:
    """Replace invisible Unicode marks with nothing (and \xa0 with space)."""
    # Non-breaking/thin spaces become spaces, then the extended invisible set goes
    s = s.translate(_SPACE_TABLE)
    return _normalize_hyphens(_INVISIBLE_CHARS_RE.sub('', s))


def parse_whatsapp_txt(content: str) -> list[dict]:
    """Parse a WhatsApp .txt export into messages.
    Handles multi-line messages by joining continuation lines.
    Strips invisible Unicode marks (LRM/RLM/LTR/RTL embedding, BOM, \xa0)
    that WhatsApp iOS exports prepend to messages — otherwise the header
    regex fails and lines get merged into the previous message."""
    messages = []
    patterns = [
        r'\[(\d{1,2}\.\d{1,2}\.\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\]\s*([^:]+):\s*(.*)',
        r'(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*-\s*([^:]+):\s*(.*)',
        r'(\d{1,2}\.\d{1,2}\.\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*-\s*([^:]+):\s*(.*)',
    ]

    current_msg = None

    for raw_line in content.split('\n'):
        line = _strip_invisible(raw_line).strip()
        if not line:
            continue

        matched = False
        for pattern in patterns:
            m = re.match(pattern, line)
            if m:
                if current_msg:
                    messages.append(current_msg)
                date_str, time_str, sender, msg_content = m.groups()
                timestamp = _parse_timestamp(date_str, time_str)
                current_msg = {
                    "timestamp": timestamp,
                    "sender": sender.strip(),
                    "content": msg_content.strip(),
                }
                matched = True
                break

        if not matched and current_msg:
            current_msg["content"] += "\n" + line

    if current_msg:
        messages.append(current_msg)

    # Record image attachments per message (used by the optional image-analysis
    # layer) and drop the attachment-only lines so they don't pollute parsing.
    for msg in messages:
        msg["attachments"] = extract_attachment_names(msg["content"])
        if msg["attachments"]:
            msg["content"] = strip_attachment_markers(msg["content"]).strip()

    return messages


def _parse_timestamp(date_str: str, time_str: str) -> datetime:
    """Parse date and time strings into datetime."""
    date_str = date_str.replace('/', '.')
    formats = [
        "%d.%m.%y %H:%M:%S",
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%y %H:%M",
        "%d.%m.%Y %H:%M",
    ]
    combined = f"{date_str} {time_str}"
    for fmt in formats:
        try:
            return datetime.strptime(combined, fmt)
        except ValueError:
            continue
    return datetime.utcnow()


def _strip_media_markers(content: str) -> str:
    """Remove 'Bild weggelassen' / 'image omitted' markers from a message so the
    underlying watch listing text can still be parsed."""
    return _MEDIA_RE.sub('', content)


def should_skip_message(content: str) -> bool:
    """Check if a message should be skipped entirely.
    Skips: deleted messages, pure SOLD notifications, system messages, pure
    media-only messages. Messages that contain BOTH media markers and actual
    watch listing content are NOT skipped — the media markers are stripped
    during parsing so the listing survives."""
    # Structural skip: deleted messages
    if _SKIP_RE.search(content):
        return True
    # Pure emoji/decorative lines (no alphanumeric content)
    cleaned = _clean_text(content).strip()
    if not cleaned:
        return True
    # System messages (encryption notices, group changes)
    system_patterns = [
        r'end-to-end.*encrypted',
        r'ende-zu-ende.*verschl[üu]sselt',
        r'nachrichtendauer wurde',
        r'messages? and calls? are',
        r'die sicherheitsnummer',
        r'hat die gruppe',
        r'wurde hinzugef[üu]gt',
    ]
    for pattern in system_patterns:
        if re.search(pattern, content, re.IGNORECASE):
            return True

    # Pure SOLD: a single-line message that is just a SOLD status update.
    # Multi-line messages with SOLD inside are handled at line level in parse_stock_list.
    lines = [l.strip() for l in content.split('\n') if l.strip()]
    if len(lines) == 1 and _SOLD_ONLY_RE.match(lines[0]):
        return True

    # Pure media-only: after stripping media markers, nothing remains
    without_media = _strip_media_markers(content)
    without_media_clean = _clean_text(without_media).strip()
    if not without_media_clean:
        return True

    return False


# Aliases of 2-3 letters that also occur in ordinary dealer text ("both tag",
# "AP" inside a sentence). They only count as a brand when directly followed by
# a reference-like token or when they make up the whole line (a header).
SHORT_BRAND_ALIASES = frozenset({"pp", "ap", "rm", "vc", "gp", "bp", "fm", "jlc", "fpj", "tag", "mbf", "mb&f"})


@functools.lru_cache(maxsize=20_000)
def detect_brand_from_content(content: str) -> Optional[str]:
    """Detect brand mentioned in a message for brand-scoped matching.
    Returns canonical brand name or None. Full brand names count anywhere;
    short aliases ('ap', 'pp', 'tag', …) only in front of a reference or alone
    on a line, so 'both tag' never means TAG Heuer."""
    content_lower = remark_rules.fold(content)
    for alias, brand in sorted(BRAND_ALIASES.items(), key=lambda x: len(x[0]), reverse=True):
        # every pattern holds the alias literally: without it in the text no pattern can match
        if alias not in content_lower:
            continue
        if alias == "tag" and re.search(r'(?:white|both)\s*tags?', content_lower):
            continue
        if _brand_alias_re(alias, alias in SHORT_BRAND_ALIASES).search(content_lower):
            return brand
    return None


@functools.lru_cache(maxsize=None)
def _brand_alias_re(alias: str, short: bool) -> re.Pattern:
    a = re.escape(alias)
    if short:
        return re.compile(r'(?:^|(?<=\n))\s*\W*' + a + r'\W*\s*$'
                          r'|(?<![a-z0-9])' + a + r'\s*[:.\-]?\s*(?=[a-z]{0,5}\d{2,})', re.MULTILINE)
    return re.compile(r'(?<![a-zA-Z])' + a + r'(?![a-zA-Z])')



# Omega reference written without dots: "31030425001002" -> "310.30.42.50.01.002" (discount test, Nov 2026)
_OMEGA_UNDOTTED_RE = re.compile(r"(?<![\d.+])([1-5]\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{3})(?![\d.])")


# only the glued forms: a free-standing "vixi" is in the catalogue aliases already ("<reference> vixi <colour> jub")
_VIXI_RE = re.compile(r"(?<=\d)vixi(jub|oys)?(?![a-z])|(?<![a-z])vixi(jub|oys)(?![a-z])", re.I)
_BAGUETTE_TYPO_RE = re.compile(r"(?<![a-z])(?:baquette|bagette|baggette|baguete)(?![a-z])", re.I)


# '→ 58-01 2022 used 2.8m hkd', '67-02 Alexis n11/2026 529k usdt' in a Richard Mille list: the reference without 'RM'.
# The second part of an RM reference is 01-05, so 'MM-YY' card dates of recent years ('10-24') never match
_RM_NAMED_RE = re.compile(r"(?<![a-z])(?:rm\s?\d{2}|richard\s?mille)", re.I)
_RM_BARE_REF_RE = re.compile(r"^([^\w$€£]*(?:(?:brand\s+new|new|used)\s+)?)(\d{2}-0[1-5])(?=\s+(?:[a-z]{2,}|(?:19|20)\d{2})(?![a-z]))"
                             r"(?!\s+(?:hk|hkd|usdt?|eur|aed|arriv\w*|full|used|new)(?![a-z]))", re.I)


def _name_bare_rm_references(text: str) -> str:
    """Put 'RM' in front of a bare RM reference that starts a priced line of a message naming Richard Mille. Unread,
    the line was no watch line and its price, year and condition became an offer of the RM named elsewhere in the
    message (Jan 2 audit: five RM67-02 Italy offers from one list, three with the prices of other watches)."""
    if not _RM_NAMED_RE.search(text):
        return text
    return "\n".join(_RM_BARE_REF_RE.sub(r"\1RM\2", line) if _line_has_price(line) else line for line in text.split("\n"))


def _clean_message(content: str) -> str:
    """Line-wise ws_quality.normalize.clean: invisible characters, hyphen look-alikes, full-width forms,
    apostrophe/space thousands separators (1'480'000), '11.300,-' and '74,500/-' endings; Omega
    references written without dots get their dots back."""
    text = "\n".join(_ws_clean(line) for line in content.split("\n"))
    text = _BAGUETTE_TYPO_RE.sub("baguette", text)   # "baquette": the catalogue aliases spell it "baguette"
    # "<reference>vixi", "vixijub": the catalogue spells the VI/IX dial "VIIX"
    text = _VIXI_RE.sub(lambda m: "viix" + (" " + (m.group(1) or m.group(2)) if (m.group(1) or m.group(2)) else ""), text)
    text = _name_bare_rm_references(text)
    return _OMEGA_UNDOTTED_RE.sub(lambda m: ".".join(m.groups()), text)


def message_sections(content: str) -> list[tuple[str, str]]:
    """[(mode, text)] sections of one message, mode 'WTS' or 'WTB'. A post can carry both (a wanted list on
    top, the dealer's own stock below); each section is processed in its own mode. [] for SOLD, deleted,
    media and system messages, adverts and chatter."""
    if should_skip_message(content):
        return []
    return split_sections(_clean_message(content))


def detect_post_type(content: str) -> Optional[str]:
    """'WTS', 'WTB', 'MIXED' (both sections in one message) or None (SOLD, deleted, media, system
    messages, adverts, chatter). Decided per section by ws_quality.classify.split_sections, not by
    whichever keyword comes first."""
    modes = {m for m, _ in message_sections(content)}
    if not modes:
        return None
    return "MIXED" if len(modes) > 1 else modes.pop()


MIN_STEM_LEN = 4


def ref_stem(ref: str) -> str:
    """Reference stem: lower case, no spaces, cut at the first '.' or '-'.
    Richard Mille keeps its dash part ('RM07-01' → 'rm07-01')."""
    s = re.sub(r'\s+', '', _normalize_hyphens(ref or '').lower())
    if not s:
        return ""
    m = re.match(r'^rm\d+(?:-\d+)?', s)
    if m:
        return m.group(0)
    stem = re.split(r'[.\-]', s, maxsplit=1)[0]
    if len(stem) < MIN_STEM_LEN and len(stem) < len(s):
        # "220.10.41.21.01.003" (Omega), "911.JX.0128" (Hublot), "03.9102.9004/90.I001" (Zenith): the part
        # before the first dot is a family number shared by hundreds of watches. A stem family built on it
        # listed every Omega 220 as a "variant" of a reference the catalog did not even have (Dec 2026).
        return ""
    return stem


def digit_key(ref: str) -> str:
    """All digits of the reference stem: '5980/1A' → '59801', 'RM07-01' → '0701'."""
    return re.sub(r'\D', '', ref_stem(ref))


# The catalog index (7,000 watches, 60,000 fuzzy candidates) took 6-8 s of CPU per run and every
# upload runs twice (WTS, WTB): with 8 uploads in parallel that was a quarter of the server's
# CPU (Dec 2026). Runs share one copy, rebuilt when the catalog changes or after the TTL.
# The index is read-only after it is built.
WATCH_INDEX_TTL_SECONDS = 10 * 60
_watch_index_cache: dict = {"key": None, "at": 0.0, "index": None}
_watch_index_locks: dict = {}  # event loop -> Lock


async def _catalog_version() -> tuple:
    coll = Watch.get_motor_collection()
    last = await coll.find_one({}, {"updated_at": 1}, sort=[("updated_at", -1)])
    newest = await coll.find_one({}, {"_id": 1}, sort=[("_id", -1)])
    return await coll.count_documents({}), (last or {}).get("updated_at"), (newest or {}).get("_id")


async def cached_watch_index() -> dict:
    """The catalog index, shared by all runs (see WATCH_INDEX_TTL_SECONDS)."""
    import time

    loop = asyncio.get_running_loop()
    if loop not in _watch_index_locks:
        # A new event loop (restart, tests) may see another database: never reuse its index.
        _watch_index_locks.clear()
        _watch_index_locks[loop] = asyncio.Lock()
        _watch_index_cache.update(key=None, at=0.0, index=None)
    async with _watch_index_locks[loop]:
        key = await _catalog_version()
        c = _watch_index_cache
        if c["index"] is None or c["key"] != key or time.monotonic() - c["at"] > WATCH_INDEX_TTL_SECONDS:
            c["index"] = await build_watch_index()
            c["key"], c["at"] = key, time.monotonic()
        return c["index"]


def _bare_descriptor_alias(alias: str) -> bool:
    """An alias that is one colour / bracelet / index word ("pink", "choco", "tiffany") names no watch: the
    catalog has it on 116515LN Sundust, so every "pink" line of a dealer that wrote ANOTHER reference
    ("26231ST 2018 Pink", "25986ck pink") was matched to the Sundust (Dec 2026)."""
    from app.services.ws_quality.variants import CANON

    a = alias.strip().lower()
    return bool(a) and " " not in a and not re.search(r"\d", a) and a in CANON



def _trie_alternation(keys) -> str:
    """The keys as a prefix-tree regex: matches what "k1|k2|..." sorted longest first matches (the longer
    continuation is tried first, shorter keys on backtracking), without trying every key at every position."""
    root: dict = {}
    for key in keys:
        node = root
        for ch in key:
            node = node.setdefault(ch, {})
        node[""] = True

    def emit(node: dict) -> str:
        parts = [re.escape(ch) + emit(child) for ch, child in node.items() if ch]
        if not parts:
            return ""
        body = parts[0] if len(parts) == 1 and "" not in node else "(?:" + "|".join(parts) + ")"
        return body + "?" if "" in node else body

    return emit(root)


async def build_watch_index(jsonl_content: Optional[str] = None) -> dict:
    """Build a watch lookup index from database or JSONL.
    Returns dict with by_ws_code, by_oem_ref, by_alias, by_reference, and brands.
    All keys are stored in LOWER CASE for case-insensitive matching."""
    watches = []

    if jsonl_content:
        for line in jsonl_content.strip().split('\n'):
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                watches.append({
                    "ws_code": (data.get("ws_code") or "").strip(),
                    "brand": (data.get("brand") or "").strip(),
                    "model": (data.get("model") or "").strip(),
                    "reference": (data.get("reference") or "").strip(),
                    "oem_references": [r.strip() for r in (data.get("oem_references") or [])],
                    "aliases": [a.strip() for a in (data.get("aliases") or [])],
                    "dial": (data.get("dial") or "").strip(),
                    "bracelet": (data.get("bracelet") or "").strip(),
                    "index": (data.get("index") or data.get("indexes") or "").strip(),
                    "cover_image": (data.get("cover_image") or "").strip(),
                    "images": [i for i in (data.get("images") or []) if isinstance(i, str)],
                    "list_prices": data.get("list_prices") or {},
                    "status": (data.get("status") or "active"),
                })
            except json.JSONDecodeError:
                continue
    else:
        # Drafts are matched too (bulk spec §8.2): a watch added to the catalog as
        # a draft must not leave its listings in "not in database".
        db_watches = await Watch.find_all().to_list()

        for w in db_watches:
            watches.append({
                "ws_code": (w.ws_code or "").strip(),
                "brand": (w.brand or "").strip(),
                "model": (w.model or "").strip(),
                "reference": (w.reference or "").strip(),
                "oem_references": [r.strip() for r in (w.oem_references or [])],
                "aliases": [a.strip() for a in (w.aliases or [])],
                "dial": (w.dial or "").strip(),
                "bracelet": (w.bracelet or "").strip(),
                # Index type is not a first-class catalog field yet — fall back
                # to whatever the document carries so the vision layer can use
                # it once it exists.
                "index": (getattr(w, "index", None) or "").strip(),
                "cover_image": (w.cover_image or (w.images[0] if w.images else "") or "").strip(),
                "images": list(w.images or []),
                "list_prices": dict(getattr(w, "list_prices", None) or {}),
                "status": getattr(getattr(w, "status", None), "value", None) or str(getattr(w, "status", "") or ""),
                "produced_from": getattr(w, "produced_from", None),
                "produced_until": getattr(w, "produced_until", None),
            })

    by_ws_code = {}
    by_oem_ref = {}
    by_alias = {}
    by_reference = {}
    brands_set = set()
    # Map canonical brand name (lowercase) -> list of watches for that brand
    by_brand = {}

    for w in watches:
        brand = w["brand"]
        if brand:
            brands_set.add(brand)
            by_brand.setdefault(brand.lower(), []).append(w)

        ws = w["ws_code"].lower()
        if ws:
            by_ws_code[ws] = w

        ref = w["reference"].lower()
        if ref:
            by_reference.setdefault(ref, []).append(w)

        for oem in w["oem_references"]:
            key = oem.lower()
            if key:
                by_oem_ref.setdefault(key, []).append(w)

        for alias in w["aliases"]:
            key = alias.lower()
            if key and not _bare_descriptor_alias(key):
                by_alias.setdefault(key, []).append(w)
                # "126508 John Mayer" is also written nickname first: "John Mayer 126508"
                if ref and key.startswith(ref + " ") and len(key) > len(ref) + 2:
                    by_alias.setdefault(f"{key[len(ref) + 1:]} {ref}", []).append(w)

    if not brands_set:
        brands_set = {
            "Rolex", "Patek Philippe", "Audemars Piguet", "Richard Mille",
            "Omega", "Cartier", "Hublot", "Jaeger-LeCoultre",
            "Vacheron Constantin", "IWC", "Breitling", "Tudor",
            "Panerai", "Tag Heuer", "A. Lange & Sohne",
            "Chopard", "Girard-Perregaux", "Zenith", "Blancpain",
        }

    # Reference stems (part before the first "." or "-") and digit keys, so
    # '15210OR' finds '15210OR.OO.A056KB.01' and fuzzy matching stays within the
    # same digit sequence.
    by_stem: dict[str, list[dict]] = {}
    by_digits: dict[str, list[dict]] = {}
    for w in watches:
        keys = [w["reference"]] + w["oem_references"]
        if w["ws_code"]:
            keys.append(w["ws_code"].split()[0])
        seen_keys: set[str] = set()
        for k in keys:
            st = ref_stem(k)
            if st and st not in seen_keys:
                seen_keys.add(st)
                lst = by_stem.setdefault(st, [])
                if w not in lst:
                    lst.append(w)
            dk = digit_key(k)
            if dk and len(dk) >= 3:
                lst = by_digits.setdefault(dk, [])
                if w not in lst:
                    lst.append(w)

    # Build flat list of (searchable_string, watch_dict) for fuzzy matching
    fuzzy_candidates = []
    for w in watches:
        for s in [w["ws_code"], w["reference"]] + w["oem_references"] + w["aliases"]:
            s = s.strip()
            if s and not _bare_descriptor_alias(s.lower()):
                fuzzy_candidates.append((s.lower(), w))
    fuzzy_by_digits: dict[str, list[tuple[str, dict]]] = {}
    for s_, w in fuzzy_candidates:
        dk = digit_key(s_)
        if dk:
            fuzzy_by_digits.setdefault(dk, []).append((s_, w))
    fuzzy_by_prefix3: dict[str, list[tuple[str, dict]]] = {}
    for dk, lst in fuzzy_by_digits.items():
        if len(dk) >= 3:
            fuzzy_by_prefix3.setdefault(dk[:3], []).extend(lst)

    # Pre-compile combined regex patterns for fast match_watch() lookups.
    # Instead of iterating every key and running re.search() per key,
    # we build ONE alternation regex per dict that matches any key at word boundaries.
    def _build_combined_pattern(keys):
        """Build a single compiled regex that matches any of the given keys at word boundaries."""
        valid = [k for k in keys if k]
        if not valid:
            return None
        return re.compile(r'(?<![a-zA-Z0-9])(?:' + _trie_alternation(valid) + r')(?![a-zA-Z0-9])')

    def _build_combined_pattern_ref(keys):
        """Like _build_combined_pattern but with /- allowed after match (for references)."""
        valid = [k for k in keys if k]
        if not valid:
            return None
        return re.compile(r'(?<![a-zA-Z0-9])(?:' + _trie_alternation(valid) + r')(?![a-zA-Z0-9/\-])')

    ws_code_pattern = _build_combined_pattern(by_ws_code.keys())
    reference_pattern = _build_combined_pattern_ref(by_reference.keys())
    oem_ref_pattern = _build_combined_pattern(by_oem_ref.keys())
    alias_pattern = _build_combined_pattern(by_alias.keys())

    # Letters and digits only: "511.nx7071.rx" is the catalog's "511.NX.7071.RX", "298617- 3001" is "298617-3001".
    by_normkey: dict[str, list[dict]] = {}
    for w in watches:
        for k in [w["reference"], (w["ws_code"] or "").split(" ")[0]] + w["oem_references"]:
            nk = re.sub(r"[^a-z0-9]", "", (k or "").lower())
            if len(nk) >= 8:
                lst = by_normkey.setdefault(nk, [])
                if w not in lst:
                    lst.append(w)

    return {
        "by_normkey": by_normkey,
        "by_ws_code": by_ws_code,
        "by_oem_ref": by_oem_ref,
        "by_alias": by_alias,
        "by_reference": by_reference,
        "by_brand": by_brand,
        "by_stem": by_stem,
        "by_digits": by_digits,
        "brands": sorted(brands_set),
        "fuzzy_candidates": fuzzy_candidates,
        "fuzzy_by_digits": fuzzy_by_digits,
        "fuzzy_by_prefix3": fuzzy_by_prefix3,
        # Pre-compiled combined patterns for match_watch()
        "_ws_code_pattern": ws_code_pattern,
        "_reference_pattern": reference_pattern,
        "_oem_ref_pattern": oem_ref_pattern,
        "_alias_pattern": alias_pattern,
    }


# Dealer typos of currency codes → canonical code (generator spec §4).
# 'Full Link,OHK$1007000 USDT 129000': a stray letter glued to 'HK$' hid it, so the USDT behind the amount became
# its currency (1,007,000 USD, Dec 22 audit)
_GLUED_HKD_SIGN_RE = re.compile(r'(?<![a-z])[a-z]hk\$(?=\s?\d)', re.IGNORECASE)
_CURRENCY_TYPO_RE = re.compile(r'(?<![a-z])(?:hkld|khd|hkdd|hkkd|h\s+kd)(?![a-z])', re.IGNORECASE)
# "HKD//390k", "usdt : 35k" → "HKD 390k", "usdt 35k"
_CURRENCY_SEP_RE = re.compile(
    r'(?<![a-z])(hk\$|hkd|usdt|usd|eur|gbp|chf|aed|sgd|cny|rmb|jpy)\s*(?:/{1,3}|:)\s*(?=\d)', re.IGNORECASE)


# "S$ 160k" / "SG$160k" -> SGD, "u$ 5k" -> USD (parse_price reads a letter-prefixed '$' as a plain dollar)
_SG_USD_PREFIX_RE = re.compile(r'(?<![A-Za-z])(s\$|sg\$|u\$)\s*(?=\d)', re.I)


def _normalize_price_text(text: str) -> str:
    """Fix currency spellings before any price/currency regex runs."""
    if not text:
        return text
    text = text.replace('💲', '$').replace('：', ':').replace('＄', '$')
    text = _SG_USD_PREFIX_RE.sub(lambda m: 'sgd ' if m.group(1).lower().startswith('s') else 'usd ', text)
    text = _CURRENCY_TYPO_RE.sub('hkd', text)
    text = _GLUED_HKD_SIGN_RE.sub(' HK$', text)
    text = _CURRENCY_SEP_RE.sub(lambda m: m.group(1) + ' ', text)
    # '$107,100HKDHKD': a currency code typed twice is one currency (Dec 16: the doubled code hid the '500'
    # and the price was read as 107,000)
    text = _DOUBLED_CUR_RE.sub(r'\1', text)
    # 'naked$210100': a word glued to the currency sign of the amount (not 'HK$', 'US$', 'S$')
    # 'new125000 usdt': the condition glued to the amount (Dec 30 audit: the line had no price, so its year and
    # condition went to the watch below)
    text = _COND_GLUED_AMOUNT_RE.sub(r'\1 ', text)
    text = _WORD_GLUED_SIGN_RE.sub(
        lambda m: m.group(1) if m.group(1).lower() in _SIGN_PREFIXES else m.group(1) + ' ', text)
    return text


_DOUBLED_CUR_RE = re.compile(r'(?<![a-z])(hkd|usdt|usd|eur|gbp|chf|aed|sgd|rmb|cny|jpy)[ \t]?\1(?![a-z])', re.I)
# only with a currency behind it, and never a year ('new2024 usdt 65000') or a reference ('new126500LN')
_COND_GLUED_AMOUNT_RE = re.compile(
    r'(?<![A-Za-z])(new|used|unworn|nos)(?=(?:\d{5,8}|\d{1,3}(?:[.,]\d{3})+|\d+(?:\.\d+)?[ \t]?[km])[ \t]?'
    r'(?:hkd|hk\$|usdt|usd|eur|aed|chf|sgd|gbp|rmb|cny)(?![a-z]))', re.I)
_WORD_GLUED_SIGN_RE = re.compile(r'(?<![A-Za-z])([A-Za-z]+)(?=[$€£¥][ \t]?\d)')
_SIGN_PREFIXES = {'hk', 'us', 'u', 's', 'sg', 'au', 'a', 'c', 'ca', 'nt', 'nz', 'r',
                  'hkd', 'usd', 'usdt', 'sgd', 'aud', 'cad', 'eur', 'gbp', 'chf', 'aed', 'rmb', 'cny', 'jpy'}  # 'USD$780,100'


_EMOJI_RE = re.compile(
    r'[\U0001F300-\U0001FAFF'   # Misc Symbols, Emoticons, Dingbats, Transport, etc.
    r'\U00002702-\U000027B0'    # Dingbats
    r'\U0000FE00-\U0000FE0F'    # Variation selectors
    r'\U0000200D'               # Zero-width joiner
    r'\U0001F100-\U0001F1FF'    # Enclosed alphanumerics + regional indicators (🆕 = U+1F195)
    r'\U00002600-\U000026FF'    # Misc symbols
    r'\U00002300-\U000023FF'    # Misc technical
    r'\U0000200B-\U0000200F'    # Zero-width spaces
    r'\u2190-\u21FF'            # Arrows (→ ⇒ ➔ lists)
    r'\u25A0-\u25FF'            # Geometric shapes (▶ ▪ ●)
    r'\u2022\u2023\u2043\u00B7'  # Bullets (• ‣ ⁃ ·)
    r'\uFF5C\u2502\u2503'       # Full-width / box-drawing vertical bars (｜ │)
    r']+'
)

# LRU cache for _clean_text to avoid re-cleaning the same lines
_clean_text_cache: dict[str, str] = {}


_GLUED_BRAND_RE = re.compile(r'(?<![A-Za-z0-9])(AP|PP|ap|pp|Ap|Pp)(?=\d{4,5}(?:/\d{1,4})?[A-Za-z])')


def _clean_text(text: str) -> str:
    """Remove emoji and special decorative chars from text. Results are cached.
    Emoji are replaced with a space so adjacent tokens stay separated
    (e.g. '26240ce🖤2023' -> '26240ce 2023', not '26240ce2023')."""
    cached = _clean_text_cache.get(text)
    if cached is not None:
        return cached
    # 💲 is a dollar sign and ： a colon, not decoration — keep their meaning.
    cleaned = text.replace('💲', '$').replace('：', ':')
    cleaned = _EMOJI_RE.sub(' ', cleaned)
    # 'PP9738/1R-001', 'AP15510ST': the brand initials glued to the reference (Dec 15: such a line was read as
    # no reference, and its block took the month of the next watch's line)
    cleaned = _GLUED_BRAND_RE.sub(r'\1 ', cleaned)
    # Collapse runs of whitespace created by emoji substitution
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    # Limit cache size to prevent memory issues
    if len(_clean_text_cache) < 50000:
        _clean_text_cache[text] = cleaned
    return cleaned


_WATCH_LINE_TOKEN_RE = re.compile(r'(?<![\w+$€£.,/\-])[A-Za-z]{0,5}\d{3,}[A-Za-z0-9/\-.]*')


def _brand_line_has_reference(cleaned: str) -> bool:
    """A reference anywhere in a line that starts with a brand, also behind the condition ('JLC New Q1362510 -
    2023', 'PP New 5269R ...'): letters and at least four digits, or a bare number of five or six. A date, amount,
    phone number or count ('Rolex stock 20261231', 'Rolex Used 100pcs') is none."""
    for m in _WATCH_LINE_TOKEN_RE.finditer(cleaned):
        tok = m.group(0).rstrip('.-/')
        if _is_non_ref_token(tok, cleaned[m.end():]) or (not tok.isdigit() and _NOT_REF_TOKEN_RE.match(tok)):
            continue
        if re.fullmatch(r'\d{5,6}', tok) or (re.search(r'[A-Za-z]', tok) and sum(c.isdigit() for c in tok) >= 4):
            return True
    return False


def detect_brand_header(line: str) -> Optional[str]:
    """Detect if a line is a brand section header.
    Returns the canonical brand name or None.
    Handles lines like: '🟥🟥Patek Philippe🟥🟥', 'Ap Used ✨✨', 'RM Used Fullset✨✨',
    '🟥 🟥 Rolex 🟥 🟥', 'Patek Used ✨ ✨', 'PP stock🍰🍰', 'Ap Stock 🍰',
    'RM stock🍰🍰', 'All Brand new', 'BRAND NEW Rolex'.
    A line that carries a reference after the brand ('AP 15407ST …', 'PP 7014/1G …',
    'Rolex 126610LN 150k') is a watch line, not a header."""
    cleaned = _clean_text(line).strip()
    if not cleaned:
        return None

    # Also strip asterisks (WhatsApp bold markers)
    cleaned = cleaned.replace('*', '').strip()
    # Before the words behind 'New' / 'Used' are cut off: the reference often stands there
    if _brand_line_has_reference(_normalize_hyphens(cleaned)):
        return None
    cleaned_lower = cleaned.lower().strip()

    # Remove trailing condition/status words and "stock" to isolate brand
    # e.g. "Ap Used" -> "Ap", "PP stock" -> "PP", "RM Used Fullset" -> "RM"
    cleaned_lower = re.sub(
        r'\s+(used|new|unworn|fullset|full set|nos|stock|list|update|price)\b.*$',
        '', cleaned_lower, flags=re.IGNORECASE
    ).strip()

    # Remove leading "brand new" / "all brand new" / "all new" etc.
    cleaned_lower = re.sub(
        r'^(all\s+)?(brand\s+)?new\s+', '', cleaned_lower, flags=re.IGNORECASE
    ).strip()

    # Remove decorative dashes/underscores/asterisks
    cleaned_lower = re.sub(r'^[\-_=*\s]+|[\-_=*\s]+$', '', cleaned_lower)

    if not cleaned_lower:
        return None

    # Check against brand aliases
    if cleaned_lower in BRAND_ALIASES:
        return BRAND_ALIASES[cleaned_lower]

    for alias, brand in sorted(BRAND_ALIASES.items(), key=lambda x: len(x[0]), reverse=True):
        if cleaned_lower == alias or cleaned_lower.startswith(alias + " "):
            rest = cleaned_lower[len(alias):]
            # A reference (or any long digit run that is not a year) after the
            # brand makes this a watch line.
            for tok in re.findall(r'[A-Za-z]{0,5}\d{3,}[A-Za-z0-9/\-.]*', rest):
                if not _is_non_ref_token(tok):
                    return None
            return brand

    return None



def _is_section_header(line: str) -> bool:
    """Check if a line is a section header (brand, condition group, or decorative separator).
    These lines should NOT be parsed as watch entries."""
    cleaned = _clean_text(line).strip().lower()
    if not cleaned:
        return True  # Empty/decorative-only lines are headers

    # Known section header patterns
    if detect_brand_header(line) is not None:
        return True

    # Lines that are just condition labels like "New Fullset", "Used Fullset✨✨", "Like"
    condition_only = re.match(
        r'^(new|used|unworn|nos|like new|like|all brand new|all new|all used)\s*(fullset|full set)?\s*$',
        cleaned, re.IGNORECASE
    )
    if condition_only:
        return True

    # Lines like "—no box—香港現貨" (special notes/headers)
    if cleaned.startswith('—') or cleaned.startswith('--'):
        return True

    return False


# Leading list decoration that survives _clean_text: "- ", "* ", "> ", ": ", "| ", "#1 " ...
_LEADING_SYMBOLS_RE = re.compile(r'^[\s*\-–—>|:;,.~=_+#!]+')
# "Ref 126333", "Ref. 126333", "ref: 126333", "Reference no. 5711/1A"
_REF_LABEL_RE = re.compile(r'(?<![a-z])ref(?:erence)?\.?\s*(?:no\.?|nr\.?|number|#)?\s*[:#.]?\s*', re.IGNORECASE)
# One complete reference token: '4300V/220G-H151', '228349rbr-0036', '15210OR.OO.A056KB.01'
_REF_TOKEN_RE = re.compile(r'[A-Za-z]\d[A-Za-z]{2}\d{3,5}(?![A-Za-z0-9])|[A-Za-z]{0,5}\d{2,6}[A-Za-z]{0,8}(?:[/\-.][A-Za-z0-9]+)*')
_CURRENCY_WORDS = r'(?:hkd|usdt|usd|eur|euro|gbp|chf|aed|sgd|jpy|cny|rmb|€|£|¥|\$)'
_CURRENCY_AFTER_RE = re.compile(r'^[ \t]*(?:[kKmM]\b[ \t]*)?' + _CURRENCY_WORDS + r'(?![a-z])(?![ \t]*:?[ \t]*\d[\d,.]*(?:[ \t]?[kKmM])?(?![A-Za-z0-9]))', re.IGNORECASE)
# Tokens that are dates, never references: 10-2026, 06/2026, 29/08/2026, N10/26, W10, 2025.
_DATE_TOKEN_RE = re.compile(
    r'^(?:\d{1,2}[/\-.]\d{2,4}|\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|[nNwW]\d{1,2}(?:[/\-.]\d{2,4})?y?'
    r'|(?:19|20)\d\d(?:[/\-.]\d{1,2})?(?:y|year|years)?|\d{2}y)$'
)
# Tokens that are prices: 13.950 / 1,265,000 / 150k / 1.2m
_PRICE_TOKEN_RE = re.compile(r'^(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d+)?[kKmM])$')
# Brand words a line may start with before its reference ("AP 15407ST", "PP 7014/1G").
_LINE_BRAND_PREFIX_RE = None  # built lazily from BRAND_ALIASES


def _line_brand_prefix_re():
    global _LINE_BRAND_PREFIX_RE
    if _LINE_BRAND_PREFIX_RE is None:
        # 'RM' is part of Richard Mille references ('RM 11-03'), never stripped.
        aliases = sorted((a for a in BRAND_ALIASES if a != 'rm'), key=len, reverse=True)
        _LINE_BRAND_PREFIX_RE = re.compile(
            r'^(?:' + '|'.join(re.escape(a) for a in aliases) + r')\s+(?=[A-Za-z]{0,5}\d)', re.IGNORECASE)
    return _LINE_BRAND_PREFIX_RE


def _is_non_ref_token(token: str, following: str = "") -> bool:
    """Dates, years, prices and currency-tagged numbers are never references."""
    t = token.strip().rstrip('.-/')
    if not t:
        return True
    if _DATE_TOKEN_RE.match(t) or _PRICE_TOKEN_RE.match(t):
        return True
    if re.match(r'^20[1-3]\d[a-zA-Z]{0,8}$', t):
        suffix = re.sub(r'^20[1-3]\d', '', t).lower()
        if suffix in ('', 'y', 'year', 'years', 'used', 'new', 'unworn', 'full', 'brand', 'bnib',
                      'nos', 'mint', 'like', 'fresh', 'polished', 'worn'):
            return True
    # A bare number directly followed by a currency is a price ("35500 usdt").
    if re.match(r'^[\d.,]+$', t) and _CURRENCY_AFTER_RE.match(following or ""):
        return True
    return False


from app.services.ws_quality.dates import _FULL_DATE_RE as _POST_DATE_RE  # noqa: E402


# A list number in front of the watch: '6. ', '6) ', '6⃣ ' / '6 ⃣ ' (keycap emoji after cleaning), '12 '. Only when
# a reference-like token follows, so '5.5k' or '2 pcs' stay. Dec 21 audit: '6⃣ 126500 White 2024' had no reference
# (the line was dropped or took the year of the line above) and '12. 126500' read the reference '12'.
_LIST_NUMBER_RE = re.compile(r"^\d{1,2}\s*(?:[.)]|\ufe0f?\u20e3)?\s+(?=[A-Za-z]{0,4}[\s\-]?\d{3})")


@functools.lru_cache(maxsize=100_000)
def _extract_ref_from_line(line: str) -> Optional[str]:
    """Extract the reference/model number from a watch line.
    Strips emoji, leading list symbols (→ ▶ • - * |) and condition/status words,
    a leading brand word ("AP 15407ST", "PP 7014/1G") and a "Ref"/"Ref."/"ref:" label.
    Keeps the whole reference token: '4300V/220G-H151', '228349rbr-0036',
    '15210OR.OO.A056KB.01', '5712/1A', '5139G-010', 'RM 11-03' → 'RM11-03'.
    Rejects dates, years and prices: '10-2026', 'N10/26', 'W10', '2025', '150k', '35500 usdt'.
    When the line does not start with a reference, a reference after "Ref" anywhere
    in the line is used."""
    cleaned = _normalize_hyphens(_clean_text(line)).strip()
    if not cleaned:
        return None
    cleaned = _LEADING_SYMBOLS_RE.sub('', cleaned)
    cleaned = _LIST_NUMBER_RE.sub('', cleaned, count=1)
    cleaned = re.sub(
        r'^(?:used|new|unworn|like\s*new|brand\s*new|bnib|nos|fresh|polished)\s+',
        '', cleaned, flags=re.IGNORECASE
    ).strip()
    cleaned = _line_brand_prefix_re().sub('', cleaned, count=1)
    cleaned = re.sub(r'^' + _REF_LABEL_RE.pattern, '', cleaned, flags=re.IGNORECASE)
    if not cleaned:
        return None

    def _ref_after_label() -> Optional[str]:
        for m in _REF_LABEL_RE.finditer(cleaned):
            tm = _REF_TOKEN_RE.match(cleaned, m.end())
            if tm:
                tok = tm.group(0).rstrip('.-/')
                if not _is_non_ref_token(tok, cleaned[tm.end():]):
                    return tok
        return None

    # Reject lines that start with a year-like token (e.g., "2022y HKD 570K" is a
    # continuation line from a stock list — no reference here).
    if re.match(
        r'^20[1-3]\d(?:y|year|used|new|unworn|full|brand|mint|like|fresh|polished)?\b',
        cleaned, re.IGNORECASE,
    ):
        return _ref_after_label()
    if re.match(r'^\d{2}y\b', cleaned, re.IGNORECASE):
        return _ref_after_label()
    if _POST_DATE_RE.match(cleaned.lower()):      # "02/ 12 / 2026": the post date of a list, not a reference
        return _ref_after_label()

    # Richard Mille references with space: "RM 11-03", "RM 07-01"
    rm_match = re.match(r'^(RM\s*\d{2,4}(?:[/\-][A-Za-z0-9]+)*)\b', cleaned, re.IGNORECASE)
    if rm_match:
        return re.sub(r'^(RM)\s+', r'\1', rm_match.group(1), flags=re.IGNORECASE)

    # Currency-prefixed price tokens like "hkd910k", "usdt470k", "eur5000".
    if re.match(
        r'^(?:hkd|usdt|usd|eur|gbp|chf|aed|sgd|jpy|cny|rmb)\s*[\d.,]+\s*[kKmM]?\b',
        cleaned, re.IGNORECASE,
    ):
        return None

    m = _REF_TOKEN_RE.match(cleaned)
    if m:
        candidate = m.group(0).rstrip('.-/')
        rest = cleaned[m.end():]
        # The token must end on a word boundary ("126610LN," ok, "126610LNx" n/a).
        if candidate and not _is_non_ref_token(candidate, rest):
            return candidate
        return _ref_after_label()
    return _ref_after_label()



def _strip_diacritics(s: str) -> str:
    """Remove diacritics: 'ombré' -> 'ombre', 'grün' -> 'grun'."""
    import unicodedata
    nfkd = unicodedata.normalize('NFKD', s)
    return ''.join(c for c in nfkd if not unicodedata.combining(c))


def _resolve_descriptor(token: str) -> list[str]:
    """Resolve a token to its canonical descriptor(s).
    Returns a list: [canonical_name] if the token is a known alias, else [token].
    E.g., 'blk' -> ['black'], 'jub' -> ['jubilee'], 'rom' -> ['roman'].
    Also strips diacritics so 'ombré' resolves via 'ombre'."""
    t = token.lower().strip('.,;:!()[]')
    canonical = WATCH_DESCRIPTOR_ALIASES.get(t)
    if canonical:
        return [t, canonical.lower()]
    # Try diacritics-stripped version: 'ombré' -> 'ombre'
    t_stripped = _strip_diacritics(t)
    if t_stripped != t:
        canonical = WATCH_DESCRIPTOR_ALIASES.get(t_stripped)
        if canonical:
            return [t, t_stripped, canonical.lower()]
    return [t]


# Case metals are not dial colours: "White gold", "Rose gold", "Everose" must not
# count as a white / rose dial.
_METAL_PHRASE_RE = re.compile(
    r'(?<![a-z])(?:(?:white|rose|yellow|pink|red|everose|sedna|king|honey|moonshine|beige)\s*-?\s*gold'
    r'|everose|rolesor|sedna|wg|rg|yg)(?![a-z])',
    re.IGNORECASE,
)


def _strip_metal_tokens(tokens: Optional[list[str]]) -> list[str]:
    if not tokens:
        return []
    joined = " ".join(str(t) for t in tokens)
    joined = _METAL_PHRASE_RE.sub(" ", joined)
    return joined.split()


@functools.lru_cache(maxsize=50_000)
def _fold(s: str) -> str:
    return remark_rules.fold(s or "")


def _disambiguate_matches(matches: list[dict], line_tokens: list[str]) -> list[dict]:
    """When multiple watch candidates match, use remaining tokens on the line
    to pick the right variant.

    E.g., line '126710blnr jub n1 145.5k' with candidates [126710BLNR Jub, 126710BLNR Oys]
    -> tokens ['jub', 'n1', '145.5k'] -> 'jub' appears in ws_code '126710BLNR Jub' -> pick that one.

    Resolves descriptor abbreviations: 'blk' matches 'Black', 'cho' matches 'Chocolate'.
    Checks tokens against: ws_code, aliases, model name.
    Also checks multi-word combinations like 'paul newman' -> 'Paul Newman'.
    """
    if len(matches) <= 1:
        return matches

    # Build resolved tokens: expand abbreviations to canonical names
    resolved_tokens = []
    # 'Diamond-Set' is the words 'diamond' and 'set' ('Black, Diamond-Set' is the gem-set 126505g)
    stripped_tokens = [p for tok in _strip_metal_tokens(line_tokens)
                       for p in (str(tok).split('-') if re.fullmatch(r'[A-Za-z]{3,}(?:-[A-Za-z]{2,})+', str(tok).strip('.,;:!()[]'))
                                 else [tok]) if p]
    for i, token in enumerate(stripped_tokens):
        t = _fold(token).strip('.,;:!()[]')
        if not re.search(r'[a-z0-9]', t):
            continue  # a lone '-' / '/' / '|' is punctuation: it "matched" the hyphen of a 'Pink Bag-dia' dial
        if t == 'full' and i + 1 < len(stripped_tokens) and _fold(stripped_tokens[i + 1]).startswith(('dia', 'drill', 'pave')):
            resolved_tokens.append([t])  # "RM010RG Full diamond": the setting, not "full set"
            continue
        # Skip month codes, prices, years
        if re.match(r'^[nN]\d', t):
            continue
        if re.match(r'^[\d,.]+[kKmM]?$', t):
            continue
        if re.match(r'^20[1-2]\d', t):
            continue
        if re.match(r'^\d{2}y$', t):
            continue
        if t in ('used', 'new', 'unworn', 'nos', 'like', 'fullset', 'full', 'set',
                 'hkd', 'usd', 'usdt', 'eur', 'gbp', 'chf', 'both', 'tag', 'sticker',
                 'brand', 'sell', 'buy'):
            continue
        # A Sundust dial is pink: "116505 pink" fits the plain Sundust as well as the "Pink Bag-dia" one,
        # so the word alone leaves the variant open (review) instead of picking the dial that spells "pink".
        resolved_tokens.append(_resolve_descriptor(t) + (["sundust"] if t == "pink" else []))

    # Build a single string of all remaining tokens (resolved) for multi-word matching
    all_resolved = []
    for variants in resolved_tokens:
        all_resolved.extend(variants)
    tokens_str = " ".join(all_resolved)

    scored = []
    for w in matches:
        score = 0
        ws_lower = _fold(w["ws_code"])
        model_lower = _fold(w.get("model", ""))
        dial_lower = _fold(w.get("dial", ""))
        bracelet_lower = _fold(w.get("bracelet", ""))
        aliases_lower = [_fold(a) for a in w.get("aliases", [])]

        # Check each resolved token against ws_code, dial, bracelet, model, aliases
        for variants in resolved_tokens:
            for t in variants:
                # Check if token appears in ws_code (e.g., 'jub' in '126710BLNR Jub')
                if t in ws_lower:
                    score += 10
                    break
                # Check dial field (e.g., 'blue' in 'Blue' for dial color variants)
                if dial_lower and t in dial_lower:
                    score += 10
                    break
                # Check bracelet field (e.g., 'jubilee' in 'Jubilee')
                if bracelet_lower and t in bracelet_lower:
                    score += 10
                    break
                # Check if token appears in model
                if t in model_lower:
                    score += 5
                    break
                # Check against aliases — but SKIP alias matching for discriminating
                # descriptors (blk/white/green/…). Those should score via dial/
                # bracelet fields only. Aliases like '126508g blk' would otherwise
                # give the 'g' variant free points on any 'blk' line and collide
                # with the dedicated '126508 Blk' variant.
                if t in _DISCRIMINATING_DESCRIPTORS:
                    continue
                for alias in aliases_lower:
                    if t in alias or alias in t:
                        score += 8
                        break

        # Multi-word check: does the combined tokens_str contain part of ws_code
        # that distinguishes this variant? E.g., 'paul newman' in ws_code
        ws_parts = ws_lower.split()
        for part in ws_parts:
            if part in tokens_str and part not in _fold(matches[0]["ws_code"]).split()[:1]:
                # Only count distinguishing parts (not the base reference)
                score += 3

        # Check full alias match in tokens string
        for alias in aliases_lower:
            if alias in tokens_str:
                score += 10

        scored.append((score, w))

    # Sort by score descending
    scored.sort(key=lambda x: x[0], reverse=True)

    # Require confidence: top score must clear an absolute threshold AND
    # beat the runner-up by a safe margin. Otherwise return the close
    # candidates unchanged so the caller routes the row to needs_review.
    # Prevents silently picking the wrong variant on thin wins
    # (e.g. 126508g scored 18 vs 126508 Blk scored 16 was previously enough).
    MIN_CONFIDENT = 10
    MARGIN = 5

    if scored[0][0] >= MIN_CONFIDENT and (
        len(scored) == 1 or scored[0][0] - scored[1][0] >= MARGIN
    ):
        return [scored[0][1]]

    # Not confident enough — return all candidates within MARGIN of the top.
    if scored[0][0] > 0:
        cutoff = scored[0][0] - MARGIN
        close = [w for s, w in scored if s >= cutoff]
        if len(close) > 1:
            return close

    # No disambiguation possible
    return matches


# Cache for fuzzy match results to avoid redundant computation.
# Value is (matched_watches, best_score) so callers can make confidence decisions.
_fuzzy_match_cache: dict[tuple[str, Optional[str]], tuple[list[dict], Optional[int]]] = {}
# Counter for fuzzy matches in current run (reset per process_generation call)
_fuzzy_match_count = 0

# Minimum score to even consider a fuzzy candidate.
FUZZY_SCORE_THRESHOLD = 85
# A fuzzy hit is never "confident": a reference the text does not literally name is not that watch, however
# similar (5712R -> 5712/1R, 5167/1A -> 5167A, 77450SR -> 77450ST, 279171G -> 279171 scored 85-100). Every fuzzy
# match is routed to needs_review as "similar reference - please verify"; the catalogue watch stays a candidate.
FUZZY_CONFIDENT_THRESHOLD = 101  # > any rapidfuzz score


def fuzzy_match_ref(
    ref: str, watch_index: dict, brand_hint: Optional[str] = None
) -> tuple[list[dict], Optional[int]]:
    """Fuzzy-match a reference string against the watch index using rapidfuzz.
    Called as a fallback when exact/substring matching fails.
    Returns (list of matched watches, best score) — both empty/None if no good match."""
    ref_lower = ref.lower().strip()
    if len(ref_lower) < 3:
        return [], None

    cache_key = (ref_lower, brand_hint.lower() if brand_hint else None)
    if cache_key in _fuzzy_match_cache:
        return _fuzzy_match_cache[cache_key]

    # Fuzzy only within the same digit sequence: RM0701 ≠ RM7201,
    # 5980/1A ≠ 5905/1A, 116613LN ≠ 126613LN. Letters may differ, digits may not.
    ref_dk = digit_key(ref_lower)
    if not ref_dk and re.search(r'[.\-]', ref_lower) and not ref_stem(ref_lower) and re.match(r'^[a-z0-9]{1,3}[.\-]', ref_lower):
        # "220.10.41.21.01.003": no stem to keep the search inside one digit sequence, and a full dotted
        # reference that is not in the catalog is another watch, never a "similar" one (89 % = another dial).
        _fuzzy_match_cache[cache_key] = ([], None)
        return [], None
    if ref_dk:
        by_dk = watch_index.get("fuzzy_by_digits")
        if by_dk is None:
            candidates = [(s, w) for s, w in watch_index.get("fuzzy_candidates", []) if digit_key(s) == ref_dk]
        else:
            candidates = list(by_dk.get(ref_dk, []))
    else:
        candidates = watch_index.get("fuzzy_candidates", [])
    if not candidates:
        _fuzzy_match_cache[cache_key] = ([], None)
        return [], None

    # Filter candidates by brand if hint is available
    if brand_hint:
        brand_lower = brand_hint.lower()
        filtered = [(s, w) for s, w in candidates if w["brand"].lower() == brand_lower]
        if filtered:
            candidates = filtered

    # Extract just the searchable strings for rapidfuzz
    choices = [s for s, _ in candidates]

    results = process.extract(
        ref_lower,
        choices,
        scorer=fuzz.WRatio,
        limit=5,
    )

    if not results:
        _fuzzy_match_cache[cache_key] = ([], None)
        return [], None

    # Filter by threshold
    good_matches = [(match_str, score, idx) for match_str, score, idx in results if score >= FUZZY_SCORE_THRESHOLD]

    if not good_matches:
        _fuzzy_match_cache[cache_key] = ([], None)
        return [], None

    # Deduplicate by ws_code
    seen_ws = set()
    matched_watches = []
    best_score = 0
    for _, score, idx in good_matches:
        _, watch = candidates[idx]
        ws = watch["ws_code"].lower()
        if ws and ws not in seen_ws:
            matched_watches.append(watch)
            seen_ws.add(ws)
            if score > best_score:
                best_score = int(score)

    result = (matched_watches, best_score if matched_watches else None)

    # Limit cache size
    if len(_fuzzy_match_cache) < 10000:
        _fuzzy_match_cache[cache_key] = result

    return result


# --- OpenAI JSON-array calls -------------------------------------------------
# Both text passes ask for a bare JSON array. A reply that hits the token budget is
# cut off mid-array, so a plain json.loads() used to drop every verdict in the
# batch. Batches are kept small enough that a full reply fits, truncated
# replies are salvaged element by element, and the items they left out are
# sent again.

AI_MAX_TOKENS = 16384
AI_REQUEST_TIMEOUT = 150.0  # seconds per request
AI_RETRY_DELAY = 2.0        # seconds before the single retry of a failed call
AI_BATCH_SIZE = 150         # ~60-80 output tokens per element keeps a reply under AI_MAX_TOKENS
AI_MAX_CONCURRENT = 8


def _strip_code_fence(content: str) -> str:
    content = (content or "").strip()
    if content.startswith("```"):
        content = content.split("\n", 1)[1] if "\n" in content else content[3:]
        if content.endswith("```"):
            content = content[:-3]
    return content.strip()


def _parse_json_array(content: str) -> list[dict]:
    """Parse a JSON array of objects. When the array is cut off, return the
    elements that are complete. Returns [] when nothing usable is found."""
    text = _strip_code_fence(content)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    if parsed is not None:
        return []

    start = text.find("[")
    if start == -1:
        return []
    decoder = json.JSONDecoder()
    items: list[dict] = []
    pos = start + 1
    while True:
        while pos < len(text) and text[pos] in " \t\r\n,":
            pos += 1
        if pos >= len(text) or text[pos] != "{":
            break
        try:
            obj, pos = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            break  # the truncated tail
        if isinstance(obj, dict):
            items.append(obj)
    return items


async def _request_json_array(client, prompt: str, label: str) -> tuple[list[dict], bool]:
    """One chat completion that must answer with a JSON array, retried once
    when the call fails or the reply is not an array.
    Returns (elements, truncated)."""
    from app.core.config import settings
    from app.services import ai_budget, ai_credit

    if ai_credit.is_exhausted("openai"):
        return [], False  # the pipeline discards this run and waits for credit

    for attempt in (1, 2):
        if not await ai_budget.allowed():
            logger.info(f"{label}: daily AI budget reached, batch skipped")
            return [], False  # same as no AI: the rows keep their deterministic result
        try:
            response = await client.chat.completions.create(
                model=settings.OPENAI_TEXT_MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_completion_tokens=AI_MAX_TOKENS,
            )
        except Exception as e:
            logger.warning(f"{label}: OpenAI call failed (attempt {attempt}): {type(e).__name__}: {e}")
            if ai_credit.check("openai", e):
                break  # retrying cannot help until someone adds credit
            if attempt == 1:
                await asyncio.sleep(AI_RETRY_DELAY)
            continue

        await ai_budget.record(settings.OPENAI_TEXT_MODEL, getattr(response, "usage", None),
                               "match" if "matching" in label.lower() else "verify")
        choice = response.choices[0]
        truncated = choice.finish_reason == "length"
        items = _parse_json_array(choice.message.content or "")
        if truncated:
            logger.warning(f"{label}: reply hit the token budget, salvaged {len(items)} elements")
        if items or truncated:
            return items, truncated
        logger.warning(f"{label}: reply was not a JSON array (attempt {attempt})")
    return [], False


async def _run_ai_batches(items: list[dict], request, label: str, timeout: Optional[float]) -> list[dict]:
    """Send `items` (each carrying a unique "index") through `request(batch)` in
    concurrent batches. Items a truncated reply left out are sent once more, in
    two halves. Batches still running at `timeout` are cancelled, but results of
    the batches that finished are kept."""
    semaphore = asyncio.Semaphore(AI_MAX_CONCURRENT)

    async def run(batch: list[dict], resend_missing: bool = True) -> list[dict]:
        async with semaphore:
            results, truncated = await request(batch)
        if truncated and resend_missing:
            answered = {r.get("index") for r in results}
            missing = [it for it in batch if it["index"] not in answered]
            if missing:
                logger.info(f"{label}: re-sending {len(missing)} items left out by a truncated reply")
                half = (len(missing) + 1) // 2
                for part in (missing[:half], missing[half:]):
                    if part:
                        results.extend(await run(part, resend_missing=False))
        return results

    batches = [items[i:i + AI_BATCH_SIZE] for i in range(0, len(items), AI_BATCH_SIZE)]
    if not batches:
        return []
    logger.info(f"{label}: {len(items)} items in {len(batches)} batches (max {AI_MAX_CONCURRENT} concurrent)")

    tasks = [asyncio.create_task(run(b)) for b in batches]
    done, pending = await asyncio.wait(tasks, timeout=timeout)
    for task in pending:
        task.cancel()
    if pending:
        logger.warning(f"{label}: {len(pending)}/{len(tasks)} batches unfinished after {timeout}s "
                       f"— keeping the {len(done)} that finished")

    results: list[dict] = []
    for task in done:
        if task.exception() is not None:
            logger.error(f"{label}: batch failed: {task.exception()}")
            continue
        results.extend(task.result())
    return results


def _line_names_watch(text: str, watch: dict) -> bool:
    """True when `text` literally names the catalogue watch's reference (ws_quality.evidence.names_watch):
    '5712R' does not name 5712/1R, '5167/1A' does not name 5167A, '279171G' does not name 279171."""
    forms, short = watch_forms(watch.get("ws_code") or "", watch.get("reference") or "",
                               watch.get("oem_references") or [], watch.get("aliases") or [])
    return names_watch(text or "", forms, short)


# Dealers repost the same lists every hour, so the same unmatched line comes back with the same
# candidates. The model's raw answer for a line depends only on the line text (first 400 characters,
# what the prompt shows), the candidates as the prompt renders them, and the model. Bump
# MATCH_CACHE_VERSION when the AI matching prompt changes.
MATCH_CACHE_VERSION = "m1"
_match_cache = AnswerCache("ai_match_cache", "AI matching")


def _match_key(item: dict, cand_lines: list[str]) -> str:
    import hashlib
    from app.core.config import settings

    text = re.sub(r"\s+", " ", (item.get("content") or "")[:400]).strip().lower()
    cands = "\n".join(sorted(line.strip().lower() for line in cand_lines))
    return hashlib.sha1("|".join([MATCH_CACHE_VERSION, text, cands, settings.OPENAI_TEXT_MODEL])
                        .encode("utf-8")).hexdigest()


def _cacheable_match_answer(answer: dict) -> bool:
    conf = answer.get("confidence")
    return (isinstance(conf, (int, float)) and not isinstance(conf, bool)
            and isinstance(answer.get("ws_code"), (str, type(None))))


async def batch_ai_match(
    unmatched_lines: list[dict],
    watch_index: dict,
    timeout: Optional[float] = None,
) -> list[dict]:
    """Use OpenAI GPT-5.2 to match unmatched lines against the watch catalog.
    Processes ALL unmatched lines in batches (no cap).

    Each item in unmatched_lines: {"index": int, "content": str, "brand_hint": str|None}
    Returns list of {"index": int, "ws_code": str, "watch": dict|None,
                      "ai_brand": str, "ai_model": str, "ai_ws_code": str,
                      "confidence": int, "in_catalog": bool}
    """
    from openai import AsyncOpenAI
    from app.core.config import settings
    import asyncio

    if not settings.OPENAI_API_KEY:
        logger.warning("OPENAI_API_KEY not set, skipping AI matching")
        return []

    if not unmatched_lines:
        return []

    # Only 5–10 catalog candidates per line are sent (§4) — never the whole
    # catalog. Callers pass them as item["candidates"]; otherwise a shortlist is
    # built here.
    ws_code_to_watch = {w["ws_code"].lower(): w for w in watch_index["by_ws_code"].values()}
    allowed: dict[int, set[str]] = {}
    for item in unmatched_lines:
        cands = item.get("candidates")
        if cands is None:
            cands = [w["ws_code"] for w in shortlist_candidates(item.get("content", ""), watch_index,
                                                                item.get("brand_hint"), limit=10)]
        item["candidates"] = list(cands)[:10]
        allowed[item["index"]] = {c.lower() for c in item["candidates"]}

    def _cand_line(ws: str) -> str:
        w = ws_code_to_watch.get(ws.lower())
        if not w:
            return ""
        refs = [r for r in [w["reference"]] + w.get("oem_references", []) + w.get("aliases", []) if r]
        extra = " ".join(f"{k}={w.get(k)}" for k in ("dial", "bracelet") if w.get(k))
        return f"    - {w['ws_code']} | {w['brand']} {w.get('model', '')} | refs: {', '.join(refs[:8])} {extra}".rstrip()

    client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY, timeout=AI_REQUEST_TIMEOUT)

    async def process_batch(batch_lines: list[dict]) -> tuple[list[dict], bool]:
        parts = []
        for item in batch_lines:
            cand_lines = [c for c in (_cand_line(ws) for ws in item.get("candidates", [])) if c]
            parts.append(
                f"[{item['index']}] {item['content'][:400]}\n  candidates:\n"
                + ("\n".join(cand_lines) if cand_lines else "    (none — identify by your knowledge, ws_code null)")
            )
        lines_text = "\n".join(parts)

        prompt = f"""You are an expert luxury watch dealer reference matcher. Match each WhatsApp dealer message line to the correct watch from the catalog.

Each line comes with its own short list of catalog candidates. ws_code MUST be one
of that line's candidates, or null when none of them is the watch.

REFERENCE FORMAT GUIDE:
Watch references follow brand-specific patterns:
- Rolex: 6-digit number + optional letter suffix (126334G, 126500LN, 228238A, 126710BLNR)
  Suffixes: G=Gold dial, LN=Lunette Noire, BLNR=Blue/Black, BLRO=Blue/Red, CHNR=Choco/Black, TBR=Tiger bracelet
- Patek Philippe: 4-5 digits + slash + variant (5711/1A, 7118/1200R, 5980/60G, 5167A)
  Letter suffix = case material: R=Rose Gold, G=White Gold, A=Steel, P=Platinum, J=Yellow Gold
- Audemars Piguet: 5-digit (15510ST, 26240OR, 26715ST) — sometimes with full OEM (26240ST.OO.1320ST.08)
  ST=Steel, OR=Rose Gold, CE=Ceramic, BC=White Gold, TI=Titanium
- Richard Mille: RM + 2-3 digit number + optional dash suffix (RM07-01, RM11-03, RM035, RM055)
  Watch out: "RM 11-03" (with space) = "RM11-03" — normalize by removing the space
- Omega: dot-separated (310.30.42.50.01.001) or simplified (310.30.42)
- Cartier: alphanumeric codes (WHSA0042, WGBB0035, W2020033)
- Hublot: 3 digits + dot + alphanumeric (441.NX.1171.RX, 645.QG.5217.RX)

DEALER ABBREVIATIONS (used in messages to describe watch variants):
Color/Dial: blk/bk=Black, wht/wh=White, blu=Blue, grn=Green, grey/gray=Grey, choc/cho=Chocolate,
  champ=Champagne, yml=Yellow, sun=Sundust, mete=Meteorite, tiff=Tiffany, pn=Paul Newman,
  ice=Ice Blue, mop=MOP (mother of pearl), ombre/ombré=Ombre, pave/paved=Paved
Bracelet: jub=Jubilee, oys=Oyster, rom/roma=Roman numeral
GMT bezels: blnr=Blue/Black (Batman), blro=Blue/Red (Pepsi), gnrn/grnr=Green/Black (Sprite),
  vtnr=Green/Black (Destro), chnr=Chocolate/Black (Root Beer)
Other: tbr=Tiger Eye bracelet, pistachio=Pistachio dial

BRAND ALIASES: pp=Patek Philippe, ap=Audemars Piguet, rm=Richard Mille, jlc=Jaeger-LeCoultre,
  vc=Vacheron Constantin, fpj=F.P. Journe, bp=Blancpain, gp=Girard-Perregaux, fm=Franck Muller

DATE CODES: N1-N12 = month codes (N1=Jan, N12=Dec), 19y=2019, 20y=2020, 25y=2025
Price suffixes: k=thousands (387k=387,000), m=millions (1.17m=1,170,000)
Currency: HKD (Hong Kong Dollar), USDT/USD, EUR, GBP, CHF — HKD is default for HK/CN/SG dealers

MATCHING RULES:
1. NEVER match across brands — a Tudor ref must stay Tudor, never become Rolex. A 5990 (Patek) must not match a 5905 (also Patek but different model).
2. Match the EXACT reference first. If the catalog has "126710BLNR Jub" and the line says "126710 blnr jub", that's a match.
3. If the catalog has the reference but with a different descriptor (e.g., "126500LN White" but line says "126500 blk"), match to the BLACK variant if it exists; otherwise ws_code null (put your best guess in suggested_ws_code). A reference that is not in the catalog is NEVER mapped to a similar one: 5712R is not 5712/1R, 5167/1A is not 5167A, 279171G is not 279171, 77450SR is not 77450ST. ws_code is only set when the line literally names that watch's reference.
4. Common confusions to avoid: 5990 ≠ 5905, 7118 ≠ 7128, 5268 ≠ 5269, 228348 ≠ 228398, 128238 ≠ 228238
5. If no catalog match exists but you can confidently identify the watch, provide a suggested_ws_code.
6. A ws_code typically = reference + key descriptor (e.g., "126710BLNR Jub", "5711/1A White", "15500ST Blue")
7. Confidence: 0-100. >90 = certain match, 80-90 = likely match, <80 = uncertain. Set 0 for unidentifiable lines.
8. Multi-watch lines (comma/slash separated refs like "5167, 5711, 5712") — match the FIRST ref only.
9. Lines that are just years ("2022y HKD 570K") or conditions ("Unworn fullset") are NOT watches — confidence 0.

UNMATCHED LINES:
{lines_text}

Respond with ONLY a JSON array. Each element:
{{"index": <line_index>, "ws_code": "<catalog_ws_code_or_null>", "brand": "<brand>", "model": "<model_name>", "suggested_ws_code": "<your_best_ws_code>", "confidence": <0-100>, "in_catalog": <true_if_ws_code_matched>}}

JSON array:"""

        return await _request_json_array(client, prompt, "AI matching")

    # Lines answered before come from the cache; only the misses are sent to the model.
    keys = {item["index"]: _match_key(item, [c for c in (_cand_line(ws) for ws in item["candidates"]) if c])
            for item in unmatched_lines}
    cached = await _match_cache.get_many(list(keys.values()))
    hits = {idx: {**cached[k], "index": idx} for idx, k in keys.items() if k in cached}
    todo = [item for item in unmatched_lines if item["index"] not in hits]

    # An answer is cached only when it came in a complete reply: a reply cut off by the token limit,
    # a batch skipped for the daily budget and a failed call give no entry.
    answered_clean: set = set()

    async def process_batch_tracked(batch_lines: list[dict]) -> tuple[list[dict], bool]:
        results, truncated = await process_batch(batch_lines)
        if not truncated:
            answered_clean.update(r.get("index") for r in results)
        return results, truncated

    fresh = await _run_ai_batches(todo, process_batch_tracked, "AI matching", timeout) if todo else []
    sent_indices = {item["index"] for item in todo}
    to_store: dict[str, dict] = {}
    for item in fresh:
        idx = item.get("index")
        if idx in sent_indices and idx in answered_clean and _cacheable_match_answer(item):
            to_store[keys[idx]] = {k: v for k, v in item.items() if k != "index"}
    await _match_cache.put_many(to_store)
    logger.info(f"AI matching: {len(unmatched_lines)} lines, {len(hits)} from cache, {len(todo)} sent")
    ai_results = list(hits.values()) + fresh

    all_results = []
    for item in ai_results:
        ws_code = item.get("ws_code")
        idx = item.get("index")
        confidence = item.get("confidence", 0)
        if idx is None or not isinstance(confidence, (int, float)) or confidence < 1:
            continue

        # The model's in_catalog flag is not trusted: a ws_code counts as in the
        # catalog only when it actually resolves to a catalog watch.
        watch = ws_code_to_watch.get(ws_code.lower()) if isinstance(ws_code, str) and ws_code else None
        if watch is not None and allowed.get(idx) is not None and ws_code.lower() not in allowed[idx]:
            watch = None  # outside this line's candidates → not trusted
        all_results.append({
            "index": idx,
            "ws_code": ws_code,
            "watch": watch,
            "ai_brand": item.get("brand") or "",
            "ai_model": item.get("model") or "",
            "ai_ws_code": item.get("suggested_ws_code") or ws_code or "",
            "confidence": confidence,
            "in_catalog": watch is not None,
        })

    logger.info(f"AI matching: {len(all_results)}/{len(unmatched_lines)} lines answered")
    return all_results


# Dealers repost the same lists all day with one line changed; every repost sent 2,000-3,000 rows to
# the AI verification and OpenAI answered with timeouts (Dec 2026: 57% of the parsed lines had been
# verified before). A verdict depends only on the item (line, current match, price, candidates), so
# the same item reuses it for VERDICT_CACHE_DAYS. Bump VERDICT_CACHE_VERSION when the prompt changes.
VERDICT_CACHE_DAYS = 14  # was 3; the hit rate was ~91% and OpenAI cost is capped by AI_DAILY_BUDGET_USD
VERDICT_CACHE_VERSION = "v1"
_verdict_index_ready = False


def _verdict_key(it: dict, mode: str) -> str:
    import hashlib

    text = re.sub(r"\s+", " ", (it.get("original_text") or "")[:400]).strip().lower()
    cands = ",".join(sorted(c.lower() for c in (it.get("candidates") or [])[:8]))
    parts = [VERDICT_CACHE_VERSION, mode, text, (it.get("current_ws_code") or "").lower(),
             str(it.get("current_price") or ""), (it.get("current_currency") or "").upper(), cands,
             (it.get("brand_hint") or "").lower()]
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def _verdict_collection():
    return Watch.get_motor_collection().database["ai_verdict_cache"]


async def _cached_verdicts(items: list[dict], mode: str) -> dict[int, dict]:
    """{item index: verdict} for the items verified before. Never fails the run."""
    global _verdict_index_ready
    try:
        coll = _verdict_collection()
        if not _verdict_index_ready:
            await coll.create_index("expires_at", expireAfterSeconds=0)
            await coll.create_index("key", unique=True)
            _verdict_index_ready = True
        keys = {_verdict_key(it, mode): it["index"] for it in items}
        out: dict[int, dict] = {}
        async for d in coll.find({"key": {"$in": list(keys)}, "expires_at": {"$gt": datetime.utcnow()}}):
            out[keys[d["key"]]] = {**d["verdict"], "index": keys[d["key"]]}
        return out
    except Exception as e:
        logger.warning(f"AI verification cache unavailable: {e}")
        return {}


async def _store_verdicts(items: list[dict], verdicts: list[dict], mode: str) -> None:
    from pymongo import UpdateOne

    by_index = {it["index"]: it for it in items}
    expires = datetime.utcnow() + timedelta(days=VERDICT_CACHE_DAYS)
    ops = []
    for v in verdicts:
        it = by_index.get(v.get("index"))
        if it is None or v.get("action") not in ("keep", "flip", "demote"):
            continue
        key = _verdict_key(it, mode)
        verdict = {k: val for k, val in v.items() if k != "index"}
        ops.append(UpdateOne({"key": key}, {"$set": {"key": key, "verdict": verdict, "expires_at": expires}},
                             upsert=True))
    if not ops:
        return
    try:
        await _verdict_collection().bulk_write(ops, ordered=False)
    except Exception as e:
        logger.warning(f"AI verification cache not saved: {e}")


async def batch_ai_verify(
    items: list[dict],
    watch_index: dict,
    mode: str,
    timeout: Optional[float] = None,
) -> list[dict]:
    """Use OpenAI GPT-5.2 to VERIFY deterministic matches and prices.

    Each input item: {
        "index": int,
        "original_text": str,
        "current_ws_code": str | None,      # what the deterministic pipeline chose (None if ambiguous/unmatched)
        "current_price": str | None,        # formatted price (e.g. '1,815,000')
        "current_currency": str | None,     # e.g. 'HKD'
        "candidates": list[str],            # short-list of ws_codes the deterministic pipeline considered
        "brand_hint": str | None,
    }

    Returns list of {
        "index": int,
        "action": "keep" | "flip" | "demote",   # keep=current is fine, flip=change ws_code, demote=send to needs_review
        "ws_code": str,                          # when flipping; else echoes current
        "price": str | None,
        "currency": str | None,
        "confidence": int,                       # 0-100
        "reason": str,
    }

    Decision rules (enforced in prompt):
    - Be DECISIVE. If text says 'black', pick the black variant; never return "both options".
    - A literal ws_code in the text is ground truth.
    - Color/descriptor mismatches are not-matches (5205R Green doesn't match 'blk').
    - Never merge variants (5167A ≠ 5167A Black).
    - Verify the price too: 17,5€ = 17,500 EUR; 'hkd 850k' = 850,000 HKD.
    - If confidence < 80, recommend demote; confidence ≥ 95 required to FLIP an existing match.
    """
    from openai import AsyncOpenAI
    from app.core.config import settings
    import asyncio

    if not settings.OPENAI_API_KEY:
        logger.warning("OPENAI_API_KEY not set, skipping AI verification")
        return []
    if not items:
        return []

    # Build a compact catalog lookup keyed by lower ws_code
    ws_to_watch = {}
    for ws_lower, watch in watch_index["by_ws_code"].items():
        ws_to_watch[ws_lower] = watch

    client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY, timeout=AI_REQUEST_TIMEOUT)

    def _format_item(it: dict) -> str:
        cand_block = ""
        for ws in it.get("candidates", [])[:8]:
            w = ws_to_watch.get(ws.lower())
            if not w:
                continue
            dial = w.get("dial") or "-"
            brac = w.get("bracelet") or "-"
            aliases = ", ".join((w.get("aliases") or [])[:6]) or "-"
            cand_block += f"  - {w['ws_code']} | {w['brand']} {w.get('model','')} | dial={dial} bracelet={brac} aliases={aliases}\n"
        if not cand_block:
            cand_block = "  (no short-list provided)\n"
        return (
            f"[{it['index']}]\n"
            f"  text: {it['original_text'][:400]}\n"
            f"  current: ws_code={it.get('current_ws_code') or 'NONE'} price={it.get('current_price') or 'NONE'} "
            f"currency={it.get('current_currency') or 'NONE'}\n"
            f"  brand_hint: {it.get('brand_hint') or 'NONE'}\n"
            f"  candidates:\n{cand_block}"
        )

    async def process_batch(batch_items: list[dict]) -> tuple[list[dict], bool]:
        items_text = "\n".join(_format_item(it) for it in batch_items)

        prompt = f"""You are an expert luxury watch dealer verifying WhatsApp dealer messages against a catalog.
Your job: VERIFY each row's ws_code AND price. Be decisive. Never say "both options".

MATCHING RULES (enforce strictly):
1. A literal ws_code in the text is ground truth. If text says '126508g blk', the ws_code is '126508g' (the literal match wins over color).
2. Color words decide between variants: 'blk'/'black' -> the Black variant, NEVER the 'g' (Gold) variant if a Black variant exists in the short-list.
3. If the short-list has Black, White, Green and the text says 'black', pick Black — do NOT return Green just because Green is in the short-list.
4. Never merge variants: '5167A' is NOT the same as '5167A Black'. If the text gives plain '5167A' with no descriptor, pick the short-list entry whose ws_code is exactly '5167A' (no extra descriptor); if none exists, demote.
5. Never cross brands (Tudor ref stays Tudor, etc).
6. If no candidate fits the descriptors on the line, set action=demote (confidence 0-79).

PRICE VERIFICATION:
- Dealer shorthand: 'k' = thousands, 'm' = millions. '850k' = 850,000. '1.815m' = 1,815,000. '2.05m' = 2,050,000.
- A number written directly next to a currency is in thousands unless it is already a full amount: '17,5€' and '17.5€' = 17,500 EUR, '125€' and '125.00€' = 125,000 EUR, '435.000€' = 435,000 EUR. Integers of 4+ digits are full amounts: '10000€' = 10,000 EUR.
- Currency precedence for bare amounts (no currency symbol): HK/CN/MO/SG -> HKD; DE/FR/IT/ES/NL/BE/AT/PT/IE/FI/GR/LU/SK/SI/EE/LV/LT/MT/CY/HR -> EUR; UK/GB -> GBP; CH -> CHF; US/JP/AE/others -> USD.
- Symbol '$' means HKD for HK/CN/MO/SG senders, USD otherwise.
- USDT should be normalized to USD in the currency field.
- If the text quotes the same watch in several currencies (e.g. 'hkd1.815m usd235.5k'), each is correct: keep the current price and currency. Never flip only to switch to another currency the text also quotes.

DECISION:
- action='keep': current ws_code and price are correct. Set confidence 80-100.
- action='flip': current ws_code is wrong (or was NONE) and a candidate clearly fits. Only use this if confidence >= 95. Supply the corrected ws_code (must be from candidates or text-literal). Also include corrected price/currency.
- action='demote': ambiguous or no good match. Supply confidence 0-79 and a short reason. This sends the row to human review.

MODE: {mode}  (WTS = seller ad with price; WTB = buy-request, price may be absent)

ITEMS TO VERIFY:
{items_text}

Respond with ONLY a JSON array, one element per item:
{{"index": <int>, "action": "keep"|"flip"|"demote", "ws_code": "<ws_code>", "price": "<formatted or null>", "currency": "<ISO or null>", "confidence": <0-100>, "reason": "<short>"}}

JSON array:"""

        return await _request_json_array(client, prompt, "AI verification")

    cached = await _cached_verdicts(items, mode)
    todo = [it for it in items if it["index"] not in cached]
    fresh = await _run_ai_batches(todo, process_batch, "AI verification", timeout) if todo else []
    await _store_verdicts(todo, fresh, mode)
    logger.info(f"batch_ai_verify: returned {len(fresh) + len(cached)} verdicts "
                f"({len(cached)} of {len(items)} from cache)")
    return list(cached.values()) + fresh


# Tokens we consider distinguishing descriptors (color/dial/bracelet/style markers).
# If a line contains any of these and none of them matches the candidate's
# ws_code / dial / bracelet / aliases, we refuse to assign the candidate.
_DISCRIMINATING_DESCRIPTORS = frozenset({
    # Basic colors
    "blk", "black", "wht", "white", "blu", "blue", "grn", "green", "grey", "gray",
    "red", "pink", "purple", "violet", "champ", "champagne", "gold", "silver",
    "brown", "lavender", "slate", "navy", "olive", "khaki", "ivory", "cream",
    "beige", "taupe", "bronze", "rose", "salmon", "coral", "teal", "turquoise",
    "turqoise", "mint", "lime", "amber", "yellow", "orange", "magenta", "fuchsia",
    "indigo",
    # Premium / specialty dials
    "mete", "meteorite", "onyx", "pave", "paved", "ombre", "ombré",
    "chocolate", "choc", "choco", "coffee", "mop", "ruby", "sapphire", "emerald",
    "tiffany", "tiff", "pistachio", "sodalite", "rainbow", "wimbledon", "wim",
    "roman", "rom", "roma", "sundust", "sun", "yml", "pikachu", "nadal",
    "diamond", "diamonds", "dia", "baguette",
    # Bracelet / style markers
    "jubilee", "jub", "oyster", "oys", "leather", "fluted", "motif", "omb",
})


def _has_descriptor_conflict(candidate: dict, line_tokens: Optional[list[str]]) -> bool:
    """Return True when the line contains a discriminating descriptor that
    does NOT appear in the candidate's ws_code / dial / bracelet / aliases.
    Used to reject a sole candidate when the line clearly describes a
    different variant (e.g. line says 'blk' but only 'Green' exists in catalog).
    """
    if not line_tokens:
        return False
    ws_lower = _fold(candidate.get("ws_code") or "")
    dial_lower = _fold(candidate.get("dial") or "")
    bracelet_lower = _fold(candidate.get("bracelet") or "")
    aliases_lower = [_fold(a or "") for a in candidate.get("aliases", [])]
    haystack = " ".join([ws_lower, dial_lower, bracelet_lower] + aliases_lower)
    # Expand the haystack's own abbreviations ('126300 Jub' also means jubilee).
    expanded = []
    for word in re.findall(r'[a-z]+', haystack):
        canonical = WATCH_DESCRIPTOR_ALIASES.get(word)
        if canonical:
            expanded.append(canonical.lower())
        if word == "sundust":
            expanded.append("pink")  # a Sundust dial is pink
    haystack = haystack + " " + " ".join(expanded)

    stripped_toks = _strip_metal_tokens(line_tokens)
    for ti, raw in enumerate(stripped_toks):
        t = _fold(raw).strip().strip('.,;:!()[]')
        if not t:
            continue
        if t == 'fullgold' or (t == 'gold' and ti > 0 and _fold(stripped_toks[ti - 1]) in ('full', 'solid', 'all')):
            # "full gold" is the case. A variant that does not name it (116598TBR Diamond Bracelet) still fits;
            # one that does ("15510OR Blue Full Gold") is matched on its words as before.
            continue
        # Skip month codes, prices, years, common non-descriptor words
        if re.match(r'^[nN]\d', t) or re.match(r'^[\d,.]+[kKmM]?$', t):
            continue
        if re.match(r'^20[1-2]\d', t) or re.match(r'^\d{2}y$', t):
            continue
        variants = _resolve_descriptor(t)
        for v in variants:
            if v in _DISCRIMINATING_DESCRIPTORS:
                if v not in haystack:
                    return True
                break
    return False


def _line_has_descriptor(tokens: Optional[list[str]]) -> bool:
    for t in _strip_metal_tokens(tokens):
        for v in _resolve_descriptor(_fold(str(t))):
            if v in _DISCRIMINATING_DESCRIPTORS:
                return True
    return False


def _unique_watches(candidates) -> list[dict]:
    result, seen = [], set()
    for w in candidates or []:
        ws = (w.get("ws_code") or "").lower()
        if ws not in seen:
            result.append(w)
            seen.add(ws)
    return result


def _soft_brand_filter(candidates: list[dict], brand_hint: Optional[str]) -> list[dict]:
    """The brand hint narrows candidates, but never empties the list — a wrong
    hint must not push a correct reference into "not in database"."""
    if brand_hint:
        filtered = [w for w in candidates if (w.get("brand") or "").lower() == brand_hint.lower()]
        if filtered:
            return filtered
    return candidates


def _set_diag(diag: Optional[dict], reason: str, candidates: list[dict]) -> None:
    if diag is not None:
        diag["unsure"] = True
        diag["reason"] = reason
        diag["candidates"] = list(candidates)


def _resolve_family(family: list[dict], tokens: Optional[list[str]], brand_hint: Optional[str],
                    diag: Optional[dict]) -> list[dict]:
    """Pick the variant of one reference family (same reference or same stem).

    Colour/bracelet words decide. No silent guessing: when the line has no
    descriptor and several variants exist, or the descriptors fit none of them,
    every variant is returned (→ needs review, no WS-Code pre-filled) and the
    generic catalog entry is never used as a fallback.
    """
    cands = _soft_brand_filter(_unique_watches(family), brand_hint)
    if not cands:
        return []
    has_desc = _line_has_descriptor(tokens)

    if len(cands) == 1:
        cand = cands[0]
        ws_lower = _fold(cand.get("ws_code") or "")
        ref_lower = _fold(cand.get("reference") or "")
        ws_has_descriptor = bool(ref_lower) and ws_lower.replace(ref_lower, "", 1).strip() != ""
        if has_desc and _has_descriptor_conflict(cand, tokens):
            return []  # line describes a variant the catalog does not have
        if ws_has_descriptor and not has_desc:
            # Only one (descriptor-qualified) variant is known, but the line does
            # not say which variant it is → unsure.
            _set_diag(diag, f"Variant not stated (only {cand.get('ws_code')} in catalog)", cands)
        return cands

    if not has_desc:
        _set_diag(diag, "Variant open: " + ", ".join(c["ws_code"] for c in cands if c.get("ws_code")), cands)
        return cands

    fitting = [c for c in cands if not _has_descriptor_conflict(c, tokens)]
    if len(fitting) == 1:
        return fitting
    if not fitting:
        _set_diag(diag, "No catalog variant fits the description: "
                  + ", ".join(c["ws_code"] for c in cands if c.get("ws_code")), cands)
        return cands
    picked = _disambiguate_matches(fitting, list(tokens or []))
    if len(picked) == 1:
        return picked
    _set_diag(diag, "Ambiguous variant: " + ", ".join(c["ws_code"] for c in picked if c.get("ws_code")), picked)
    return picked


_GLUED_DESCRIPTOR_RE = re.compile(
    r"^(\d{4,6}[a-z]{0,3}?)(black|blk|blue|blu|green|grn|white|wht|grey|gray|pink|choco|choc|champ|champagne|silver|sliver|"
    r"ombre|mete|meteorite|onyx|oynx|pave|tiffany|tiff|pistachio|salmon|slate|beige|cream|ivory|purple|lavender|"
    r"mint|olive|yellow|orange|red|brown|jub|jubilee|oys|oyster|rom|roman|wim|sundust)$")
_RM_MATERIAL_REF_RE = re.compile(r"^(rm\d{2,3}(?:-\d{2})?)(ti|ntpt|tpt|rg|wg|pg|ca|fq|ce|sp)$")


_CODE_LIKE_RE = re.compile(r"[a-z]{1,2}\d{3,4}|\d{4}")
# A reference whose tail is itself hyphenated ("81005-32-3080-1CX", Girard-Perregaux): every group after the stem is part
# of the variant, so another tail in the catalogue ("-11-3407-1CM") is a sibling.
_HYPHEN_TAIL_RE = re.compile(r"^\d{4,6}(?:-[a-z0-9]+){2,}$")


def _ref_suffix(ref: str) -> str:
    """What follows the stem of a reference, letters and digits only: "1100S/000G-B734" -> "b734"."""
    s = re.sub(r'\s+', '', _normalize_hyphens(ref or '').lower())
    stem = ref_stem(s)
    rest = s[len(stem):] if stem and s.startswith(stem) else ""
    return re.sub(r'[^a-z0-9]', '', rest)


def variant_code_conflict(ref: str, watch: dict) -> bool:
    """The dealer wrote a full reference with a variant code ("1100S/000G-B734", "25558/000R-9759", "CBU2080.bf0009") and
    this watch's own reference carries ANOTHER code: it is a sibling (other strap, other dial), not the watch.
    Matching it by its stem put 1100S/000G-B734 on 1100S/000G-H175 (Dec 2026). A suffix that is only a catalogue
    number of the maker (Rolex "-0036", Patek "-001": not part of the catalog reference) is no variant code."""
    want = _ref_suffix(ref)
    if not want:
        return False
    if not _CODE_LIKE_RE.fullmatch(want) and not _HYPHEN_TAIL_RE.match(_normalize_hyphens(ref or "").lower().strip()):
        return False
    own = []
    for key in (watch.get("reference"), (watch.get("ws_code") or "").split(" ")[0]):
        suf = _ref_suffix(key or "")
        if suf:
            own.append(suf)
    if not own:
        return False
    return want not in own

_TAG_WORDS = {"tag", "tags", "card", "cards", "sticker", "stickers", "strap", "box"}


def _colour_decides(tokens: Optional[list[str]], written_ref: str, watch: dict) -> bool:
    """The dealer wrote the bare reference of ONE variant ('5726/1A', alias of the Blue) and a colour word
    ('5726/1A 2016 grey'): then the colour decides among all variants of the reference. Not for "white tag"
    (a tag, not a dial), not for a nickname or another spelling of the reference."""
    toks = [str(t) for t in (tokens or [])]
    kept = [t for i, t in enumerate(toks)
            if not (i + 1 < len(toks) and _fold(toks[i + 1]).strip(".,;:") in _TAG_WORDS)]
    norm = lambda x: re.sub(r"[^a-z0-9]", "", (x or "").lower())
    return norm(written_ref) == norm(watch.get("reference")) and _line_has_descriptor(kept)


def _family_key(ref: str) -> str:
    """The part of a reference every spelling of it shares: '5711/1A' and '5711-1A' -> '5711', '278384VI' ->
    '278384', 'RM07-01' -> 'rm07-01' ('' when there is nothing to compare)."""
    r = re.sub(r"\s+", "", _normalize_hyphens(ref or "")).lower()
    if r.startswith("rm"):
        # Richard Mille keeps its dash part ('rm07-01'). The catalogue's bare alias of ONE variant ('RM007 RG')
        # is therefore no answer for a line that names 'RM07-01': it has many variants, and 19 black-ceramic
        # lines of 9 Dec 2026 were put on the rose-gold one that way. They go to review.
        return ref_stem(r)
    m = re.match(r"^[a-z]{0,2}(\d{3,})", r)
    return m.group(1) if m else ref_stem(r)


def _drop_alias_against_reference(hits: list[dict], refs: list[str]) -> list[dict]:
    """A dial word ('pink', 'choco', 'tiffany') never overrules the reference written on the line. When the
    line names a reference, only a watch of that reference family may answer to a word alias:
    '279381g17 Choco Jub' is the Rolex 279381g Choco Jub, not the Patek 5723/1R that also has the alias
    'choco'; '278384VI pink' is no 116515LN Sundust. A watch whose reference the line does not carry is
    dropped, also when the catalogue does not know the written reference at all (that line is not in the
    database, it is not the other watch)."""
    keys = {_family_key(r) for r in refs if len(re.sub(r"\D", "", r or "")) >= 3}
    keys.discard("")
    if not keys:
        return hits
    return [h for h in hits if _family_key(h.get("reference") or h.get("ws_code") or "") in keys]


def _line_references(content: str, watch_index: dict) -> list[str]:
    refs = list(find_references(content, watch_index))
    for line in content.split("\n"):
        r = _extract_ref_from_line(line)
        if r:
            refs.append(r)
    return refs


def _names_no_dial(watch: dict) -> bool:
    """A catalog entry that names no dial at all ('5980/60G': its WS code is the bare reference, no colour in
    the dial field): the colour a dealer writes ('5980/60G-001 blue') cannot contradict it."""
    ws_l, ref_l = _fold(watch.get("ws_code") or ""), _fold(watch.get("reference") or "")
    return ws_l.replace(ref_l, "", 1).strip() == "" and not (watch.get("dial") or "").strip()


def _resolve_family_lenient(family: list[dict], ref_lower: str, tokens: Optional[list[str]],
                            brand_hint: Optional[str], diag: Optional[dict]) -> list[dict]:
    """_resolve_family, except for the only entry of a reference that names no dial at all ('5980/60G', no
    colour anywhere in the catalogue): the colour the dealer writes ('5980/60G-001 blue') cannot contradict
    it. Not when the written reference carries a variant code of its own (that is the watch's sibling)."""
    resolved = _resolve_family(family, tokens, brand_hint, diag)
    suffix = _ref_suffix(ref_lower)
    if resolved or len(family) != 1 or not (suffix == "" or suffix.isdigit()) or (diag or {}).get("unsure"):
        return resolved
    return family if _names_no_dial(family[0]) else resolved


def match_watch_by_ref(ref: str, watch_index: dict, brand_hint: Optional[str] = None,
                       line_tokens: Optional[list[str]] = None,
                       return_fuzzy_score: bool = False,
                       diag: Optional[dict] = None):
    """Match a reference string against the watch index.
    Uses brand_hint to narrow by brand (soft — never empties the result) and
    line_tokens to disambiguate variants. All comparisons are case-insensitive.

    Order: ws_code → alias → OEM reference → reference → alias/ws_code in the
    whole line → reference stem (part before the first '.'/'-') → fuzzy within the
    same digit sequence.

    `diag` (optional dict) receives {"unsure": True, "reason", "candidates"} when
    the variant cannot be decided; the caller must then route to needs review
    without pre-filling a WS-Code.

    If return_fuzzy_score=True, returns (matches, fuzzy_score) where fuzzy_score
    is the best fuzzy score (int) if the fuzzy path was used, else None.
    """
    ref_lower = _normalize_hyphens(ref).lower().strip()
    tokens = list(line_tokens or [])
    in_catalog = any(ref_lower in watch_index[k] for k in ("by_ws_code", "by_reference", "by_oem_ref", "by_alias"))
    glued = None if in_catalog else _GLUED_DESCRIPTOR_RE.match(ref_lower)
    if glued:
        # "336934green jub", "124200pink", "126621choco": the colour is written straight after the number
        ref_lower = glued.group(1)
        tokens = [glued.group(2)] + tokens
    else:
        mat = _RM_MATERIAL_REF_RE.match(ref_lower)
        if mat:
            # "RM010RG Full diamond": the reference is RM010, "RG" (rose gold) tells the variant
            ref_lower = mat.group(1)
            tokens = [mat.group(2)] + tokens

    def _ret(m, score):
        if return_fuzzy_score:
            return m, score
        return m

    def _family_of(watches: list[dict]) -> list[dict]:
        fam: list[dict] = []
        for w in watches:
            r = (w.get("reference") or "").lower()
            fam.extend(watch_index["by_reference"].get(r, []) if r else [w])
        return _unique_watches(fam or watches)

    # 1. ws_code exact. A literal descriptor-qualified ws_code is ground truth;
    # a bare one equal to a reference shared with other variants is not — the
    # generic entry must not swallow '126300 Green Ombré Jubilee'.
    w = watch_index["by_ws_code"].get(ref_lower)
    if w:
        family = _family_of([w])
        if len(family) <= 1:
            return _ret([w], None)
        return _ret(_resolve_family(family, tokens, brand_hint, diag), None)

    # 2. Alias exact (an alias names one watch authoritatively).
    if ref_lower in watch_index["by_alias"]:
        matches = _soft_brand_filter(_unique_watches(watch_index["by_alias"][ref_lower]), brand_hint)
        if len(matches) == 1 and _colour_decides(tokens, ref_lower, matches[0]):
            # The written reference is also an alias of ONE variant ('5726/1A' of the Blue one): a colour the
            # dealer writes behind it ('5726/1A 2016 grey') still decides among all variants of the reference.
            family = _family_of(matches)
            decided = _resolve_family(family, tokens, brand_hint, {}) if len(family) > 1 else []
            if len(decided) == 1:          # only when the colour really singles one variant out
                matches = decided
        if len(matches) > 1:
            matches = _resolve_family(matches, tokens, brand_hint, diag)
        return _ret(matches, None)

    # 3. OEM reference exact — specific enough, only the conflict guard.
    if ref_lower in watch_index["by_oem_ref"]:
        matches = _soft_brand_filter(_unique_watches(watch_index["by_oem_ref"][ref_lower]), brand_hint)
        if len(matches) > 1:
            return _ret(_resolve_family(matches, tokens, brand_hint, diag), None)
        if (matches and _line_has_descriptor(tokens) and not _names_no_dial(matches[0])
                and _has_descriptor_conflict(matches[0], tokens)):
            return _ret([], None)
        return _ret(matches, None)

    # 4. Reference exact.
    if ref_lower in watch_index["by_reference"]:
        resolved = _resolve_family(watch_index["by_reference"][ref_lower], tokens, brand_hint, diag)
        if resolved:
            return _ret(resolved, None)
        # Nothing of the plain-reference family fits the line ("26231ST Pink": only the Green has the plain
        # reference, the Pink one is catalogued under the maker's long reference): the stem family below
        # holds every variant of this reference.

    # 4a. Reference written with a space before its suffix: "126710 grnr" → 126710GRNR (never fuzzy
    # to 126710BLRO; test chats Nov 2026). The variants of that reference are resolved as usual.
    if tokens:
        joined = ref_lower + str(tokens[0]).lower()
        if joined in watch_index["by_reference"]:
            return _ret(_resolve_family(watch_index["by_reference"][joined], tokens[1:], brand_hint, diag), None)

    # 4b. Alias / ws_code literal in the reconstructed line ("228238a black").
    if tokens:
        reconstructed_lower = (ref + " " + " ".join(str(t) for t in tokens)).lower()
        alias_pat = watch_index.get("_alias_pattern")
        ws_pat = watch_index.get("_ws_code_pattern")
        hits: list[dict] = []
        if ws_pat:
            for m in ws_pat.finditer(reconstructed_lower):
                hw = watch_index["by_ws_code"].get(m.group(0))
                if hw:
                    hits.append(hw)
        if not hits and alias_pat:
            for m in alias_pat.finditer(reconstructed_lower):
                hits.extend(watch_index["by_alias"].get(m.group(0), []))
            hits = _drop_alias_against_reference(hits, [ref])
        hits = _soft_brand_filter(_unique_watches(hits), brand_hint)
        if hits:
            if len(hits) > 1:
                hits = _resolve_family(hits, tokens, brand_hint, diag)
            return _ret(hits, None)

    # 4c. Reference stem: '15210OR' → '15210OR.OO.A056KB.01', '228349rbr-0036' →
    # '228349RBR'. Several variants on one stem: colour word decides, else unsure.
    # 4c-0. Same reference, other punctuation: "511.nx7071.rx" = "511.NX.7071.RX", "298617- 3001" = "298617-3001".
    nk = re.sub(r"[^a-z0-9]", "", ref_lower)
    by_nk = (watch_index.get("by_normkey") or {}).get(nk) if len(nk) >= 8 else None
    if by_nk:
        return _ret(_resolve_family_lenient(by_nk, ref_lower, tokens, brand_hint, diag), None)
    # 4c-1. "5000-36S40-O52A" is model 5000, variant 36S40, strap O52A: the catalog ws code is "5000 36S40".
    groups = [g for g in re.split(r'[\s\-]+', ref_lower) if g]
    if len(groups) >= 3:
        for joined in (f"{groups[0]} {groups[1]}", f"{groups[0]}-{groups[1]}"):
            hit = watch_index["by_ws_code"].get(joined)
            if hit:
                return _ret(_resolve_family(_family_of([hit]), tokens, brand_hint, diag), None)
    stem = ref_stem(ref_lower)
    by_stem = watch_index.get("by_stem") or {}
    if stem and stem in by_stem:
        family = [w for w in by_stem[stem] if not variant_code_conflict(ref_lower, w)]
        if family:
            return _ret(_resolve_family_lenient(family, ref_lower, tokens, brand_hint, diag), None)
        return _ret([], None)  # the stem exists but every watch of it carries another variant code

    # 5. Fuzzy matching fallback — only within the same digit sequence.
    global _fuzzy_match_count
    fuzzy_results, fuzzy_score = fuzzy_match_ref(ref, watch_index, brand_hint)
    fuzzy_results = [w for w in fuzzy_results if not variant_code_conflict(ref_lower, w)]
    if fuzzy_results:
        if len(fuzzy_results) > 1:
            fuzzy_results = _resolve_family(fuzzy_results, tokens, brand_hint, diag)
        elif _line_has_descriptor(tokens) and _has_descriptor_conflict(fuzzy_results[0], tokens):
            fuzzy_results = []
        if len(fuzzy_results) == 1:
            _fuzzy_match_count += 1
        return _ret(fuzzy_results, fuzzy_score)

    return _ret([], None)



# Spans that are prices or dates, never references ("$126000", "35500 usdt",
# "10-2026", "29/08/2026"). Replaced by spaces before reference scans.
_PRICE_SPAN_RE = re.compile(
    r'(?:hk\$|us\$|s\$|\$|€|£|¥|(?<![a-z])(?:hkd|usdt|usd|eur|gbp|chf|aed|sgd|cny|rmb|jpy)(?![a-z]))'
    r'[ \t]*:?[ \t]*\d[\d,.]*(?:[ \t]?[kKmMwW](?![a-z]))?'
    # "2025 $788000hkd", "2026 usd=$670K": a currency with its own amount right behind it (also after
    # a ":" / "=" and a currency sign) does not belong to the number before
    r'|(?<![A-Za-z0-9/\-.])\d[\d,.]*[ \t]?[kKmM]?[ \t]*(?:hkd|usdt|usd|eur|euro|gbp|chf|aed|dhs|sgd|cny|rmb|jpy|€|£|¥|\$)(?![a-z])(?![ \t]*[:=]?[ \t]*(?:hk\$|us\$|[$€£¥])?[ \t]*\d[\d,.]*(?:[ \t]?[kKmM])?(?:u|usdt|usd|hkd|eur|euro|gbp|chf|aed|dhs|sgd|cny|rmb|jpy)?(?![A-Za-z0-9]))'
    r'|(?<![A-Za-z0-9/\-.])\d+(?:[.,]\d+)?[ \t]?[kKmM](?![a-z0-9])',
    re.IGNORECASE,
)
_DATE_SPAN_RE = re.compile(
    r'(?<![A-Za-z0-9/\-.])(?<![rR][mM][ \t])(?:\d{1,2}[/\-.]\d{1,2}[/\-.](?:19|20)?\d{2}|\d{1,2}[/\-](?:20)?\d{2}'
    r'|[nNwW]\d{1,2}(?:[/\-](?:20)?\d{2})?y?)(?![A-Za-z0-9/\-])'
)


def _mask_prices_and_dates(text: str) -> str:
    def blank(m):
        return " " * (m.end() - m.start())
    text = _PRICE_SPAN_RE.sub(blank, text)
    return _DATE_SPAN_RE.sub(blank, text)


_RM_SPACE_RE = re.compile(r'(?<![A-Za-z0-9])(RM)[ \t](\d{2,3}(?:-\d{2})?)(?![0-9])', re.IGNORECASE)


_GEM_REF_RE = re.compile(r"(?<![a-z0-9])(\d{6})([a-z]*)(?![a-z0-9])")
_GEM_SEPARATE_G_RE = re.compile(r"^\s+g(?![a-z0-9])")
_GEM_ROLEX_TOKEN_RE = re.compile(r"(\d{6})([a-z]*)")


def _resolve_gem_pair(content: str, matches: list[dict], diag: Optional[dict] = None) -> list[dict]:
    """Rolex lists a gem-set ("g", diamond hour markers) variant next to the plain one: '126334g Grey Jub' vs
    '126334 Grey Index Jub', '126508g' vs '126508 Blk', '126518g' vs '126518LN Blk'. Dealers glue a G to the
    reference of the gem-set watch ('126518G Blk') and write the plain one without it ('126505 Blk', '126515LN
    Black'). When the candidates are exactly such a pair (one reference stem, gem-set ws_codes and plain ones,
    nothing else) and the reference the line wrote says which side it is, the descriptors (dial colour, bracelet)
    pick within that side: exactly one that does not contradict the line wins, otherwise the candidates stay as
    they were (review). A colour glued to the reference ('126334grey') is no marker; a G apart from it
    ('126519LN G') is left to review; the white-gold G of a Patek reference is never touched (Rolex, 6 digits)."""
    if len(matches) < 2 or any((w.get("brand") or "").lower() != "rolex" for w in matches):
        return matches
    gem, plain, stems = [], [], set()
    for w in matches:
        m = _GEM_ROLEX_TOKEN_RE.fullmatch(_fold((w.get("ws_code") or "").split(" ")[0]))
        if not m:
            return matches
        stems.add(m.group(1))
        ref_letters = re.sub(r"^\d+", "", re.sub(r"\s+", "", _fold(w.get("reference") or "")))
        if m.group(2) == "g" and ref_letters != "g":
            gem.append(w)
        elif m.group(2) == ref_letters and ref_letters != "g":
            plain.append((ref_letters, w))
        else:
            return matches
    if len(stems) != 1 or not gem or not plain:
        return matches
    stem = next(iter(stems))
    masked = _mask_prices_and_dates(_normalize_hyphens(content)).lower()
    written = {(m.group(2), bool(_GEM_SEPARATE_G_RE.match(masked[m.end():])))
               for m in _GEM_REF_RE.finditer(masked) if m.group(1) == stem}
    # the glued colour of '126334grey' is no letter code of the reference
    glued = {}
    for m in re.finditer(r"(?<![a-z0-9])" + stem + r"[a-z]+(?![a-z0-9])", masked):
        gm = _GLUED_DESCRIPTOR_RE.match(m.group(0))
        if gm:
            glued[m.group(0)[6:]] = (gm.group(1)[6:], m.group(0)[len(gm.group(1)):])
    if len(written) != 1:
        return matches
    letters, separate_g = next(iter(written))
    if separate_g:
        return matches
    extra: list[str] = []
    if letters in glued:
        letters, descriptor = glued[letters]
        extra = [descriptor]
    if letters == "g":
        side = gem
    elif letters == "" or letters in {rl for rl, _ in plain}:
        side = [w for rl, w in plain if letters in ("", rl)]
    else:
        return matches
    tokens = _clean_text(masked).lower().split() + extra
    fitting = [w for w in side if not _has_descriptor_conflict(w, tokens)]
    if len(fitting) != 1:
        return matches
    if diag is not None:
        for key in ("unsure", "reason", "candidates"):
            diag.pop(key, None)
    return fitting


def match_watch(content: str, watch_index: dict, brand_hint: Optional[str] = None,
                diag: Optional[dict] = None) -> list[dict]:
    """Match a listing against the index (see _match_watch_core); a Rolex catalogue pair that differs only by
    the gem-set variant is settled by the "g" the dealer did or did not write (_resolve_gem_pair)."""
    return _resolve_gem_pair(content, _match_watch_core(content, watch_index, brand_hint, diag), diag)


def _match_watch_core(content: str, watch_index: dict, brand_hint: Optional[str] = None,
                      diag: Optional[dict] = None) -> list[dict]:
    """Match a single-line or full message content against the watch index.
    Uses pre-compiled combined regex patterns. Prices and dates are masked first so
    '$126000' or '35500 usdt' are never read as references. The brand hint is soft:
    it narrows matches but never turns a real match into "not in database".
    Same-reference variants are resolved with the message's descriptor words;
    when the variant is open, all variants are returned (diag marks it unsure)."""
    # 'RM 11-03' is the reference RM11-03 (written with a space; '11-03' is no date there)
    masked = _mask_prices_and_dates(_RM_SPACE_RE.sub(r"\1\2", _normalize_hyphens(content)))
    bare_numbers = list(re.finditer(r'(?<![A-Za-z0-9/\-.,])\d{4,6}(?![A-Za-z0-9/\-.,]|[ \t]?[kKmM])', masked))
    if len(bare_numbers) >= 2:
        # "79000 tiff n12 35500 unadj": a second bare number that is the line's price is no reference,
        # whatever the catalog holds under that number.
        price = _num(_extract_price_from_line_basic(masked)[0])
        for m in bare_numbers[1:]:
            if price is not None and int(m.group(0)) == int(price):
                masked = masked[:m.start()] + " " * (m.end() - m.start()) + masked[m.end():]
    content_lower = masked.lower()
    tokens = _clean_text(masked).lower().split()

    def _collect(pattern, index_key, single=False) -> list[dict]:
        found: list[dict] = []
        if not pattern:
            return found
        for m in pattern.finditer(content_lower):
            hit = watch_index[index_key].get(m.group(0))
            if hit is None:
                continue
            if single:
                found.append(hit)
            else:
                found.extend(hit)
        return _soft_brand_filter(_unique_watches(found), brand_hint)

    def _by_family(matches: list[dict]) -> list[dict]:
        """Group by reference; a single family is resolved with the tokens."""
        refs = {(w.get("reference") or w.get("ws_code") or "").lower() for w in matches}
        if len(refs) == 1:
            r = next(iter(refs))
            family = _unique_watches(matches + watch_index["by_reference"].get(r, []))
            return _resolve_family(family, tokens, brand_hint, diag)
        return matches

    # ws_code literal (most specific). A descriptor-qualified ws_code is ground
    # truth; a bare one that is also a shared reference goes through the family.
    matches = _collect(watch_index.get("_ws_code_pattern"), "by_ws_code", single=True)
    if matches:
        qualified = [w for w in matches
                     if _fold(w.get("ws_code") or "") != _fold(w.get("reference") or "")]
        if qualified:
            return qualified
        return _by_family(matches)

    # Alias: authoritative.
    matches = _collect(watch_index.get("_alias_pattern"), "by_alias")
    if matches:
        matches = _drop_alias_against_reference(matches, _line_references(content, watch_index))
    if matches:
        alias_hits = {m.group(0) for m in watch_index["_alias_pattern"].finditer(content_lower)}
        if (len(matches) == 1 and len(alias_hits) == 1
                and len(watch_index["by_reference"].get((matches[0].get("reference") or "").lower(), [])) > 1
                and _colour_decides(tokens, next(iter(alias_hits)), matches[0])):
            # the alias is the bare reference of ONE variant ('5726/1A' of the Blue one): a colour written
            # on the line ('5726/1A 2016 grey') decides among all variants of that reference - when it
            # singles one out ('126506 ice blue' does not: the alias's variant stays)
            decided = _resolve_family(_unique_watches(matches + watch_index["by_reference"].get(
                (matches[0].get("reference") or "").lower(), [])), tokens, brand_hint, {})
            if len(decided) == 1:
                return decided
        return matches if len(matches) == 1 else _by_family(matches)

    # OEM reference: conflict guard only.
    matches = _collect(watch_index.get("_oem_ref_pattern"), "by_oem_ref")
    if matches:
        if len(matches) == 1:
            if _line_has_descriptor(tokens) and _has_descriptor_conflict(matches[0], tokens):
                return []
            return matches
        return _by_family(matches)

    # Reference.
    matches = _collect(watch_index.get("_reference_pattern"), "by_reference")
    if matches:
        return _by_family(matches)
    return []



def normalize_month_year(text: str, ref_month: int, ref_year: int, mode: str) -> str:
    """Normalize month/year strings to MM/YY format (+ suffix for WTB).
    When only a year is available (no month), returns the year as-is (e.g. '2025')
    instead of fabricating a month like '01/25'."""
    if not text:
        return ""

    text = text.strip().lower()
    suffix = "+" if mode == "WTB" else ""

    month_names = {
        "january": 1, "february": 2, "march": 3, "april": 4,
        "may": 5, "june": 6, "july": 7, "august": 8,
        "september": 9, "october": 10, "november": 11, "december": 12,
        "jan": 1, "feb": 2, "mar": 3, "apr": 4,
        "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }

    # Strip trailing 'y' suffix (common in dealer messages: N2/26y, N9/2025y)
    text_clean = re.sub(r'y$', '', text).strip()

    def _mm_yy(month: int, year: int) -> str:
        # Never a future card date (and never a month that does not exist).
        if not 1 <= month <= 12 or not 1960 <= year <= 2099:
            return ""
        if (year, month) > (ref_year, ref_month):
            return ""
        return f"{month:02d}/{year % 100:02d}{suffix}"

    # N-month / W-month only (W = wood card): n1, n12, w10
    m = re.match(r'^[nw](\d{1,2})$', text_clean)
    if m:
        month = int(m.group(1))
        year = ref_year if month <= ref_month else ref_year - 1
        return _mm_yy(month, year)

    # N-month/year: n2/26, n9/2025, w10/26, w9-2026
    m = re.match(r'^[nw](\d{1,2})[/\-](\d{2,4})$', text_clean)
    if m:
        month = int(m.group(1))
        yr = int(m.group(2))
        year = yr if yr > 99 else 2000 + yr
        return _mm_yy(month, year)

    # MM/YY or MM/YYYY: 09/25, 02/26, 02/2026, 10/92 (vintage card)
    m = re.match(r'^(\d{1,2})[/\-](\d{2,4})$', text_clean)
    if m:
        month = int(m.group(1))
        year = expand_year(int(m.group(2)))
        return _mm_yy(month, year)

    for name, num in month_names.items():
        if name in text_clean:
            month = num
            yr_match = re.search(r'(\d{2,4})', text_clean.replace(name, ''))
            if yr_match:
                year = expand_year(int(yr_match.group(1)))
            else:
                year = ref_year if month <= ref_month else ref_year - 1
            return _mm_yy(month, year)

    # Pure 4-digit year: 2024, 2025 — return as year only, not MM/YY
    m = re.match(r'^(\d{4})$', text_clean)
    if m:
        year = int(m.group(1))
        if year > ref_year:
            return ""
        return f"{year}{suffix}"

    # Pure 2-digit number: could be a year (19=2019, 25=2025)
    m = re.match(r'^(\d{2})$', text_clean)
    if m:
        year = 2000 + int(m.group(1))
        return f"{year}{suffix}"

    return text + suffix if suffix else text


def extract_month_year_from_text(content: str) -> Optional[str]:
    """Try to find month/year references in message text.
    Handles: N2/26y, N9/2025y, N3/2026, 09/25, 2024, 19y (=2019), 2025-6 (=06/2025).
    Scans ALL occurrences for each pattern before falling through to the next one."""
    # Prices never hold a date; refs glued to digits ('81010-11-3153') neither.
    content = _PRICE_SPAN_RE.sub(lambda m: " " * (m.end() - m.start()), _normalize_hyphens(content))
    content_lower = content.lower()

    # 1. N-month/year with 'y' suffix (most specific): N2/26y, N9/2025y, N3/2026y.
    # W-month (wood card: W10, W10/26, W9-2026) is read exactly like N.
    for m in re.finditer(r'\b[nNwW](\d{1,2})[/\-](\d{2,4})\s*y\b', content_lower):
        start = m.start()
        if start > 0 and content[start - 1] in ('$', '€', '£'):
            continue
        month = m.group(1)
        year = m.group(2)
        return f"n{month}/{year}"

    # 2. N-month/year without y: N2/26, N3/2026, W10/26, W9-2026
    for m in re.finditer(r'\b[nNwW](\d{1,2})[/\-](\d{2,4})\b', content_lower):
        start = m.start()
        if start > 0 and content[start - 1] in ('$', '€', '£'):
            continue
        month_val = int(m.group(1))
        year_str = m.group(2)
        # Validate: month 1-12, year looks like a year (not a model suffix like /1G)
        if 1 <= month_val <= 12 and len(year_str) >= 2:
            return f"n{m.group(1)}/{year_str}"

    # 3. N-month+year concatenated with y (N32026y, missing /): first 1-2 digits as month, rest as year
    m = re.search(r'\b[nN](\d{1,2})(\d{4})\s*y\b', content_lower)
    if m:
        month = m.group(1)
        year = m.group(2)
        return f"n{month}/{year}"

    # 3b. Full dates DD/MM/YYYY, DD.MM.YYYY, DD-MM-YYYY: 29/08/2026 → 08/26
    for m in re.finditer(r'(?<![\w/\-.])(\d{1,2})[/.\-](\d{1,2})[/.\-]((?:19|20)\d{2})(?![\w/\-])', content_lower):
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= day <= 31 and 1 <= month <= 12:
            return f"{month:02d}/{year % 100:02d}"

    # 4. YYYY/MM or YYYY-MM format: 2025/11, 2025-6
    for m in re.finditer(r'(?<![\w/\-.])(\d{4})[/\-](\d{1,2})(?![\w/\-])', content_lower):
        year = int(m.group(1))
        month = int(m.group(2))
        # Verify it's a valid year (not a reference like 5980/60)
        if 2010 <= year <= 2035 and 1 <= month <= 12:
            yr_short = year % 100
            return f"{month:02d}/{yr_short:02d}"

    # 5. N-month only: N1, N2, N10, N12, W10 (check ALL occurrences, skip model suffixes)
    for m in re.finditer(r'\b[nNwW](\d{1,2})\b', content_lower):
        month_val = int(m.group(1))
        if 1 <= month_val <= 12:
            # Make sure this isn't part of a model ref (preceded by /)
            start = m.start()
            if start > 0 and content[start - 1] == '/':
                continue
            return m.group(0)

    # 6. MM/YY or MM/YYYY format: 09/25, 02/26
    for m in re.finditer(r'(?<![\w/\-.])(?<!rm )(\d{1,2})[/\-](\d{2}|(?:19|20)\d{2})(?![\w/\-])', content_lower):
        start = m.start()
        if start > 0 and content[start - 1] in ('$', '€', '£'):
            continue
        month_val = int(m.group(1))
        if 1 <= month_val <= 12:
            return m.group(0)

    # 7. Month name with year: January 2024, Jan 2024
    m = re.search(
        r'\b((?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)\s*\d{2,4})\b',
        content_lower,
    )
    if m:
        start = m.start()
        if not (start > 0 and content[start - 1] in ('$', '€', '£')):
            return m.group(0)

    return None


def extract_year_from_line(content: str) -> Optional[str]:
    """Extract a standalone year from a watch line.
    Handles: '2024', '2022year', '2025year', '19y' (=2019), '20y' (=2020), '21y' (=2021)."""
    # Full 4-digit year: 2024, 2022year
    m = re.search(r'\b(20[1-2]\d)\s*(?:year|y)?\b', content, re.IGNORECASE)
    if m:
        return m.group(1)
    # Short 2-digit year with 'y' suffix: 19y=2019, 20y=2020, 25y=2025
    # Must NOT be preceded by N (which is month code like N2/26y) or / (which is month/year)
    m = re.search(r'(?<![nN/\-])(?:^|\s)(\d{2})y\b', content, re.IGNORECASE)
    if m:
        yr = int(m.group(1))
        if 10 <= yr <= 35:  # 2010-2035 range
            return str(2000 + yr)
    return None


def _canonicalize_currency(cur: Optional[str]) -> Optional[str]:
    """Normalize currency labels per dealer convention:
    - USDT → USD (same asset, report as USD)
    - RMB → CNY (same currency, report as CNY)
    Leaves everything else unchanged."""
    if not cur:
        return cur
    u = cur.upper()
    if u == "USDT":
        return "USD"
    if u == "RMB":
        return "CNY"
    return u


# Currency that applies to untagged prices of the message being processed (set per message by
# _process_messages_sync from ws_quality.prices.message_currency: explicit "prices in HKD", the currency
# most tagged lines use, "HK stock", the sender's country, the group's market).
_MESSAGE_CURRENCY: ContextVar[Optional[str]] = ContextVar("ws_message_currency", default=None)

_PRICE_CTX = r"(?:[.,]\d{3}|\s?(?:k|m|hkd|hk\$|usdt?|usd|eur|euros?|aed|rmb|cny|u|€|\$|£)(?![a-z]))"
_PRICE_BEFORE = re.compile(r"(?:hk\$|hkd|usdt?|eur|euros?|aed|€|\$|£)\s*[:=\-]?\s*$", re.I)


_CUR_THEN_AMOUNT_RE = re.compile(
    r"[ \t]?(?:hk\$|hkd|usdt?|eur|euros?|aed|rmb|cny|€|£|\$)[ \t]*[:=\-]?[ \t]*"
    r"(?:\d{1,3}(?:[.,]\d+)?[ \t]?[km](?![a-z0-9])|\d{1,3}(?:[.,]\d{3})+|\d{5,})(?![\d.,/\-])"
    r"(?![ \t]?(?:hkd|usdt?|usd|eur|euros?|aed|rmb|cny|€|£|\$))", re.I)


def _is_price_token(token: str, line: str) -> bool:
    """A 'reference' the extractor found that is really a price: '112' in '112,000$', '71500' in '71500 usdt', '336k'."""
    if re.fullmatch(r"\d[\d.,]*\s?[km]", token, re.I):
        return True
    for m in re.finditer(re.escape(token), line):
        if not token.isdigit():
            return False
        if _CUR_THEN_AMOUNT_RE.match(line[m.end():]):
            continue          # '103905 hkd 345k': the currency belongs to the amount behind it, '103905' is a reference
        if re.match(_PRICE_CTX, line[m.end():m.end() + 8], re.I) or _PRICE_BEFORE.search(line[max(0, m.start() - 8):m.start()]):
            return True
    return False


_REF_SHAPES_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:\d{2,4}(?:\.\d{1,4}){3,6}|\d{5,6}[A-Za-z]{1,6}|\d{4}/\d{1,4}[A-Za-z]{0,3}(?:-\d{3})?|\d{4}[A-Za-z]{1,3}(?:-\d{3})?"
    # Patek reference with a space for the slash: '5990 1423g' (5990/1423G), '5260 355r' (5260/355R)
    r"|[4-7]\d{3}[ \t]\d{3,4}[GgRrJjPp])(?![A-Za-z0-9])")


# '6800USD', '16100usdt', '12k' - an amount glued to its currency or unit is never a reference
_GLUED_AMOUNT_RE = re.compile(r"\d+(?:usdt?|hkd|eur|aed|rmb|cny|k|m|u|y|yr|year|mm)", re.I)


@functools.lru_cache(maxsize=100_000)
def _reference_tokens(text: str) -> tuple[str, ...]:
    """References written in `text`; their digits are masked so they can never be read as a price
    ('Looking for 126518 black' has no price, '228235 white rom w11 448k' costs 448k)."""
    out: list[str] = []
    for line in text.split("\n"):
        r = _extract_ref_from_line(line)
        if r and len(re.sub(r"[^A-Za-z0-9]", "", r)) >= 4 and not _is_price_token(r, line) \
                and not _GLUED_AMOUNT_RE.fullmatch(r):
            out.append(r)
        for m in _REF_SHAPES_RE.findall(line):
            if not _GLUED_AMOUNT_RE.fullmatch(m):
                out.append(m)
    return tuple(out)


def _fmt_amount(amount: Optional[int]) -> Optional[str]:
    return f"{amount:,}" if amount else None


def _bare_currency(sender_country: Optional[str]) -> str:
    """Currency of an untagged price: the message context, else the sender's home currency."""
    return _MESSAGE_CURRENCY.get() or _default_currency_for_country(sender_country)


def extract_price(content: str, sender_country: Optional[str] = None) -> tuple[Optional[str], Optional[str]]:
    """Currency-tagged (or k/m) price of a text. Returns (formatted_price, currency) or (None, None).
    One parser for the whole generator: ws_quality.prices.parse_price, with the message currency as context.
    Reference tokens are never read as prices, '$' is HKD in a Hong Kong context and USD elsewhere (never
    GBP/EUR), '160000 hkd 12/2025' is 160,000, apostrophe thousands separators work, a currency written
    after one number is not attached to the next one ('212000aed 450000hkd')."""
    t = _normalize_price_text(content)
    p = parse_price(t, sender_country, _MESSAGE_CURRENCY.get(), _reference_tokens(t))
    if p.amount and p.how != "bare":
        return _fmt_amount(p.amount), p.currency
    return None, None


def extract_wtb_price(content: str, sender_country: Optional[str] = None, message: str = "") -> tuple[Optional[str], Optional[str]]:
    """Target price of a buy request, from ws_quality.wtb.parse_wtb_line: 'target 80k', 'budget: 105k HKD',
    'Price Target 15-16k' (upper end), 'n11 136000 can confirm', '2.39M can confirm'. A bare number is never
    a price ('Looking for 126518 black' has none), and no target means (None, None) - never a default currency."""
    f = parse_wtb_line(_normalize_price_text(content), message, sender_country)
    return (_fmt_amount(f["price"]), f["currency"]) if f["price"] else (None, None)


def _apply_discount(price_val: float, discount_pct: float) -> str:
    """Apply a discount percentage to a price and return formatted string."""
    discounted = price_val * (1 - discount_pct / 100)
    return f"{int(discounted):,}"


# Retail-price markers (§7): "retail 93200", "rrp", "lp", "hkr 68500", "hkretail",
# "list price", "shop".
_RETAIL_MARKER = r'(?<![a-z])(?:hk\s?retail|hkr|retail|rrp|msrp|lp|list\s?price|shop(?:\s?price)?)(?![a-z])'
_CUR_OPT = r'(?:[ \t]*(?:hk\$|us\$|\$|€|£|hkd|usdt|usd|eur|gbp|chf|aed|sgd|cny|rmb|jpy)[ \t]*)?'
_MARKED_RETAIL_RE = re.compile(
    r'\(?[ \t]*' + _RETAIL_MARKER + r'[ \t]*[:\-~≈]?[ \t]*' + _CUR_OPT + r'(\d[\d,.]*(?:[ \t]?[kKmM](?![a-z]))?)(?!\d)(?![ \t]*%)' + _CUR_OPT
    + r'(?:[ \t]*[-−]?[ \t]*(?<![\d.,])(\d{1,2}(?:[.,]\d)?)[ \t]*%(?![ \t]*new))?'
    + r'(?:[ \t]*=[ \t]*' + _CUR_OPT + r'(\d[\d,.]*(?:[ \t]?[kKmM](?![a-z]))?)' + _CUR_OPT + r')?[ \t]*\)?',
    re.IGNORECASE,
)


def _pct(raw: str) -> float:
    return float(raw.replace(',', '.'))


def _num(formatted: Optional[str]) -> Optional[float]:
    try:
        return float(formatted.replace(',', '')) if formatted else None
    except ValueError:
        return None


def price_info(text: str, sender_country: Optional[str] = None, line_level: bool = True) -> dict:
    """Price of a listing with the §7 retail / discount rules.

    1. Two numbers, one marked retail ('hkd 71764 (retail 93200 -23%)') → the
       unmarked number.
    2. Only a marked retail price with % ('hkr 68500 -15%') → calculated (58,225);
       a result written after '=' wins.
    3. Number + % without marker ('$32700 -9%') → calculated for now, but flagged
       (`needs_list_check`) so the caller compares it with the catalog list price.

    Returns {"price", "currency", "discount_pct", "base_price", "needs_list_check"}.
    """
    t = _normalize_price_text(text or "")
    info = {"price": None, "currency": None, "discount_pct": None, "base_price": None,
            "needs_list_check": False}

    def _base(s: str) -> tuple[Optional[str], Optional[str]]:
        if line_level:
            return _extract_price_from_line_basic(s, sender_country)
        p, c = extract_price(s, sender_country)
        if not p:
            p, c = _extract_price_from_line_basic(s, sender_country)
        return p, c

    marked = list(_MARKED_RETAIL_RE.finditer(t))
    if marked:
        remainder = t
        for m in reversed(marked):
            remainder = remainder[:m.start()] + " " + remainder[m.end():]
        p, c = _base(remainder)
        if p:
            info.update(price=p, currency=c)
            return info
        m = marked[0]
        base = _format_price(m.group(1))
        cur = _base(m.group(0))[1] or ("HKD" if re.search(r'hk', m.group(0), re.I) else
                                       _bare_currency(sender_country))
        if m.group(3):
            info.update(price=_format_price(m.group(3)), currency=cur, base_price=base)
            return info
        if m.group(2) and base:
            pct = _pct(m.group(2))
            info.update(price=_apply_discount(_num(base), pct), currency=cur, discount_pct=pct, base_price=base)
            return info
        # 'HKR 109700 - 06/26 - Big Bang ... - less 37 %': the discount is further along the line
        lone = lone_discount(remainder) if base else None
        if lone and 3 <= lone <= 70:
            info.update(price=_apply_discount(_num(base), lone), currency=cur, discount_pct=lone, base_price=base)
            return info
        return info

    # The digits of a reference are never the base of a discount: '81015-52-002-52A 320k HKD' is not 81015 -52 %.
    d = find_discount(mask_references(t, _reference_tokens(t)))
    if not d:
        # ... but '176500-25%' is no reference: a hyphenated number with a percent sign right behind it is a list
        # price less a discount (Bvlgari lists: 'Bvlgari 103149 / 176500-25%')
        d = find_discount(t)
        if d and not d.percent_sign:
            d = None
    if d:
        tag = d.currency_tag
        if tag == "$":
            cur = _dollar_currency(sender_country, _MESSAGE_CURRENCY.get())
        elif tag:
            cur = _canonicalize_currency({"€": "EUR", "£": "GBP", "hk$": "HKD", "us$": "USD", "euro": "EUR",
                                          "euros": "EUR"}.get(tag, tag))
        else:
            cur = _bare_currency(sender_country)
        base = f"{d.base:,}"
        if d.impossible:
            info.update(price=None, currency=cur, discount_pct=d.pct, base_price=base,
                        discount_error=f"Impossible discount -{d.pct:g}% on {d.base:,} {cur}")
            return info
        # A bare "-17" (no %) is the dealer's own list-price-minus-discount form: always applied. The catalogue
        # list-price check below only judges a written "%" (a bare one used to be kept as "already net" whenever
        # the catalogue list price happened to sit ~17% higher, so one list was read two ways).
        info.update(price=f"{d.price:,}", currency=cur, discount_pct=d.pct, base_price=base,
                    needs_list_check=d.percent_sign)
        return info

    p, c = _base(t)
    info.update(price=p, currency=c)
    # A discount written BEFORE the price ("Wssa0083 N11 -20% $87200") is a remark: the price is already net
    # (owner rule). Except when the number is the catalogue list price itself ("WSSA0030, -15%, N10 - HKD 60,000"
    # with HK list 60,000 is 51,000, it used to show at full retail): apply_list_price_rule applies it then.
    lone = _discount_before_price(t, p, _base) if p else None
    if lone:
        info.update(discount_pct=lone, base_price=p, needs_list_check=True, discount_before=True)
    return info


def _discount_before_price(t: str, price: str, base) -> Optional[float]:
    """The '-NN%' / 'less NN' written on the price's own line, or alone on the line right above it."""
    lines = [ln for ln in t.split("\n") if ln.strip()]
    for i, ln in enumerate(lines):
        if base(ln)[0] != price:
            continue
        for cand in (ln, lines[i - 1] if i else None):
            if cand is None or (cand is not ln and base(cand)[0]):
                continue
            pct = lone_discount(cand)
            if pct and MIN_LONE_DISCOUNT <= pct <= 70:
                return pct
        return None
    return None


MIN_LONE_DISCOUNT = 3


def apply_list_price_rule(info: dict, watch: Optional[dict], rates: Optional[dict] = None,
                          tolerance: float = 0.06) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Rule 3 of §7 for 'number −x%' without a retail marker.

    ≈ catalog list price → the number is the retail price → calculate.
    ≈ list price − discount → the number already is the dealer price → keep.
    Otherwise (or no list price) → review. Returns (price, currency, review_reason).
    """
    if info.get("discount_error"):
        return None, info.get("currency"), info["discount_error"]
    if not info.get("needs_list_check"):
        return info.get("price"), info.get("currency"), None
    base = _num(info.get("base_price"))
    pct = info.get("discount_pct") or 0
    cur = info.get("currency")
    list_prices = (watch or {}).get("list_prices") or {}
    if base is None:
        return info.get("price"), cur, "Discount without a readable base price"
    if list_prices:
        from app.core.market_constants import LIST_PRICE_CURRENCY
        from app.services import fx as fx_service
        rates = rates or fx_service.cached_rates()
        for country, lp in list_prices.items():
            if not lp:
                continue
            lp_cur = LIST_PRICE_CURRENCY.get((country or "").upper())
            if not lp_cur:
                continue
            base_in_lp = fx_service.convert(base, cur, lp_cur, rates)
            if base_in_lp is None:
                continue
            if abs(base_in_lp - lp) <= lp * tolerance:
                if info.get("discount_before"):
                    return _apply_discount(base, pct), cur, None
                return info.get("price"), cur, None
            if abs(base_in_lp - lp * (1 - pct / 100)) <= lp * tolerance:
                return f"{int(round(base)):,}", cur, None
    # No list price that says otherwise: dealers post list price minus discount (discount test, Nov 2026).
    return info.get("price"), cur, None


def _extract_price_from_line_basic(line: str, sender_country: Optional[str] = None) -> tuple[Optional[str], Optional[str]]:
    """Currency-tagged price, else the most price-like bare number on the line (k/m first, else the last
    plain number). A bare number counts only with k/m or 4+ digits - '143k Datejust 28' is 143,000, never 28
    (a case size). Reference tokens and N/W month codes are masked. Currency of a bare number: message context."""
    t = _normalize_price_text(line)
    p = parse_price(t, sender_country, _MESSAGE_CURRENCY.get(), _reference_tokens(t))
    return (_fmt_amount(p.amount), p.currency) if p.amount else (None, None)


def extract_price_from_line(line: str, sender_country: Optional[str] = None) -> tuple[Optional[str], Optional[str]]:
    """Extract price from a single watch line.
    Handles stock list formats: '5968A N2 1.17m hkd', '126334G Black Jub N12 138,000'
    N1, N2, N10, N12, W10 are month codes — NOT prices.
    Retail/discount forms follow §7 (see price_info): '$565000-25%', 'hkr 68500 -15%',
    'hkd 71764 (retail 93200 -23%)'.
    """
    info = price_info(line, sender_country, line_level=True)
    return info["price"], info["currency"]



def extract_all_prices(content: str, sender_country: Optional[str] = None) -> list[tuple[str, str]]:
    """Extract all price+currency pairs from a message.
    Returns list of (formatted_price, currency) tuples, ordered by preference:
    USDT/USD > EUR/GBP/CHF > HKD > other."""
    prices = []

    # Find all currency-tagged prices (case-insensitive — mixed-case tokens
    # like "Hkd", "Usdt" appear in real data).
    all_patterns = [
        (r'usdt\s*([\d,.]+[kKmM]?)', "USDT"),
        (r'usd\s*([\d,.]+[kKmM]?)', "USD"),
        (r'([\d,.]+[kKmM]?)\s*usdt', "USDT"),
        (r'([\d,.]+[kKmM]?)\s*usd', "USD"),
        (r'hkd\s*([\d,.]+[kKmM]?)', "HKD"),
        (r'([\d,.]+[kKmM]?)\s*hkd', "HKD"),
        (r'(\d{3,9})\s*hkd', "HKD"),
        (r'(\d{3,9})\s*usdt', "USDT"),
        (r'(?:eur|€)\s*([\d,.]+[kKmM]?)', "EUR"),
        (r'(?:gbp|£)\s*([\d,.]+[kKmM]?)', "GBP"),
        (r'(?:rmb|cny|¥)\s*([\d,.]+[kKmM]?)', "CNY"),
        (r'([\d,.]+[kKmM]?)\s*(?:rmb|cny)', "CNY"),
    ]

    seen_positions = set()
    for pattern, currency in all_patterns:
        for m in re.finditer(pattern, content, re.IGNORECASE):
            pos = m.start()
            # Avoid double-counting overlapping matches
            if any(abs(pos - sp) < 5 for sp in seen_positions):
                continue
            raw = m.group(1).strip()
            formatted = _format_price(raw)
            if formatted:
                prices.append((formatted, _canonicalize_currency(currency)))
                seen_positions.add(pos)

    # Sort by currency preference
    currency_priority = {"USD": 0, "EUR": 2, "GBP": 3, "CHF": 4, "HKD": 5, "CNY": 6}
    prices.sort(key=lambda x: currency_priority.get(x[1], 99))

    return prices


def _normalize_adjacent_currency_price(raw: str) -> str:
    """When a price is written adjacent to a currency symbol/suffix, always
    treat it as thousands. Luxury watches are never priced in the single or
    low-hundreds range of any currency, so dealers writing `125€` mean 125k EUR.

    Examples:
        '17,5'   -> '17.5k'  -> 17,500
        '17.5'   -> '17.5k'
        '9,8'    -> '9.8k'
        '125'    -> '125k'   -> 125,000
        '125.00' -> '125k'   -> 125,000
        '435.000'-> '435k'   -> 435,000
        '1.815m' -> '1.815m' (k/m suffix preserved)
        '1,265,000' -> '1,265,000' (5+ digit integer already a full price)

    Rules:
    - Values already carrying a k or m suffix are left untouched.
    - Integers of 4+ digits are treated as already a full price (e.g.
      '10000€' stays 10,000 — user wrote the full amount).
    - Anything else (small integers, European decimals, 3-digit "thousands"
      separators) gets ×1000.
    """
    s = raw.strip()
    if not s:
        return s
    # Already has k/m suffix — leave for _format_price to expand.
    if re.match(r'^[\d.,]+[kKmM]$', s):
        return s

    # Classify: small decimal (`17,5` / `9.8` / `125.00`) vs 3-digit-decimal
    # (`435.000` = European thousands separator) vs full integer.
    # Rule: always treat as thousands for luxury-watch dealer messages.
    small_dec = re.match(r'^(\d{1,3})[,.](\d{1,2})$', s)
    if small_dec:
        return f"{small_dec.group(1)}.{small_dec.group(2)}k"

    # 3-digit decimal (thousands-sep): '435.000' means 435,000 — already whole.
    three_dec = re.match(r'^(\d{1,3})[,.](\d{3})$', s)
    if three_dec:
        # e.g. '435.000' -> '435000' already a full price, leave.
        return s

    # Mixed-separator (e.g. '1,265.5' or '1,265,000') — already a full price.
    if s.count(',') + s.count('.') >= 2:
        return s

    # Pure integer — treat as thousands. '125' -> '125k', '10000' -> leave.
    if re.match(r'^\d+$', s):
        if len(s) >= 4:
            return s  # '10000' is already a full amount
        return f"{s}k"

    return s


def _format_price(raw: str) -> Optional[str]:
    """Format a raw price string: expand k/m, add commas.
    Rejects values that look like years (2010-2035) unless they have k/m suffix."""
    raw = raw.strip().replace(' ', '')
    # A comma in a short k/m-suffixed value is the European decimal comma
    # ("1,16m" = 1.16 million, "1,5k" = 1,500). A comma in a longer value
    # (already comma-grouped thousands like "1,185,000") is the US separator.
    # Heuristic: if there is exactly one comma and at most one digit/no-digit
    # before it ends in k/m, treat the comma as a decimal point.
    _ksuf = re.match(r'^(\d{1,3}),(\d{1,3})\s*([kKmM])$', raw)
    if _ksuf:
        raw = f"{_ksuf.group(1)}.{_ksuf.group(2)}{_ksuf.group(3)}"
    else:
        raw = raw.replace(',', '')
    # Double dots like "144..5" are likely reference numbers, not prices
    if '..' in raw:
        return None

    # Sanity cap applied at the end of each path — no watch is priced above
    # 50M in any currency; anything higher is a parsing error.
    SANITY_CAP = 50_000_000

    m = re.match(r'^([\d.]+)\s*[mM]$', raw)
    if m:
        try:
            # Use round() to avoid float drift: 2.05 * 1_000_000 = 2_049_999.999...
            val = round(float(m.group(1)) * 1000000)
            if val > SANITY_CAP:
                return None
            return f"{val:,}"
        except ValueError:
            return None

    m = re.match(r'^([\d.]+)\s*[kK]$', raw)
    if m:
        try:
            val = round(float(m.group(1)) * 1000)
            if val > SANITY_CAP:
                return None
            return f"{val:,}"
        except ValueError:
            return None

    try:
        if '.' in raw and raw.count('.') > 1:
            # Multiple dots — all are thousands separators: 1.208.000 → 1208000
            raw = raw.replace('.', '')
        elif '.' in raw:
            parts = raw.split('.')
            if len(parts[1]) == 3:
                # Single dot with 3-digit decimal part.
                # European thousands separator: "62.000" → 62000, "1.208" → 1208
                # BUT NOT when the integer part is already large (1208000.000 is NOT 1,208,000,000)
                # A real European number uses dots for grouping: "1.208.000" (has 2 dots, handled above)
                # If integer part has >3 digits, this dot is a decimal point, not thousands separator
                if len(parts[0]) <= 3:
                    raw = raw.replace('.', '')
                # else: keep as decimal (e.g., "1208000.000" → float 1208000.0 → 1,208,000)

        val = float(raw)
        if val < 1:
            return None
        # Reject values that look like years (2010-2035)
        if 2010 <= val <= 2035 and val == int(val):
            return None
        # Sanity cap: no watch price exceeds 50M in any currency.
        # Values above this threshold are parsing errors (e.g., 1,208,000,000).
        if val > 50_000_000:
            return None
        return f"{int(val):,}"
    except ValueError:
        return None


# Remarks that contain the word "new" but describe a replaced part, not the
# watch's condition ("New Clasp" on a used watch). Removed before condition
# keywords are matched.
_NEW_PART_RE = re.compile(
    r'(?<![a-z0-9])new\s+(?:clasps?|buckles?|papers?|certificates?|cards?|calibers?|calibres?|straps?|bracelets?|bezels?|dials?|hands|crystals?|movements?|styles?|models?)(?![a-z0-9])'
)


def _find_condition(text: str, conditions: dict[str, str]) -> Optional[str]:
    """Return the condition of the longest keyword found as a whole word.
    Word boundaries keep 'new' from firing inside 'renew' or 'news'."""
    text_lower = _NEW_PART_RE.sub(' ', text.lower())
    for keyword in sorted(conditions.keys(), key=len, reverse=True):
        if re.search(r'(?<![a-z0-9])' + re.escape(keyword) + r'(?![a-z0-9])', text_lower):
            return conditions[keyword]
    return None


_N_DATE = re.compile(r"(?<![A-Za-z0-9])N\s?(?:0?[1-9]|1[0-2])(?:\s?[/.\-]\s?(?:20)?\d{2})?(?![0-9])", re.I)


# --- WTS condition: three states (Unworn / Used / none), first matching rule wins ------------------
# 1. condition word in the line  2. N-month (card date)  3. section header above  4. the year.
# "none" (None here, "" in the CSV) = the line does not tell us; such offers stay out of the
# Unworn and Used prices and only count for "all".
# "N12(second-hand)", "2nd hand" (Dec 30 audit). Not the seconds hand of the dial ("blue second hand").
_SECOND_HAND = (r"(?<![a-z])(?<!central )(?<!centre )(?<!center )(?<!sweep )(?<!small )(?<!running )(?<!blue )"
                r"(?<!red )(?<!black )(?<!white )(?<!green )(?<!gold )(?<!orange )(?<!yellow )"
                r"(?:second|(?<!\d)2nd)[\s-]?hand(?![a-z])")
_WTS_USED_RE = re.compile(
    r"(?<![a-z])(?:like\s*new|as\s*new|used|pre[\s-]?owned|polished|scratch\w*|worn)(?![a-z])"
    r"|" + _SECOND_HAND +
    # "2010 fresh service", "just serviced": a serviced watch has been worn ("fresh" here is the service, not the watch)
    r"|(?<![a-z])(?:fresh(?:ly)?|just|recently|full(?:y)?)\s*servic(?:e|ed)(?![a-z])"
    r"|(?<![\d.,])9\d\s*%(?!\s*(?:off|deposit|discount|(?:full\s*)?stickers?|plastics?|protective))|二手"
    # "- Mint 04/2016", "mint condition": a used grade. Not "mint green" / "mint jub" (a dial colour).
    r"|(?:(?<=-\s)|(?<=-)|(?<=–\s))mint(?![a-z])(?!\s*(?:green|dial|jub|oys))|(?<![a-z])mint\s*cond\w*"
)
_WTS_UNWORN_RE = re.compile(
    r"(?<![a-z])(?:brand\s*new|bnib|b\.n\.i\.b|unworn|un-worn|nos|fresh|sealed|stickers?|stickered|unsized|new)(?![a-z])"
    "|\U0001F195"
)
_NEW_NOT_CONDITION_RE = re.compile(
    r"(?<![a-z])new\s+(?:style|model|bracelet|dial|buckle|card|clasp|strap)s?(?![a-z])"
)


def _wts_word_condition(text: str) -> Optional[str]:
    """Rule 1. Used words win over Unworn words ("like new", "99% new" are Used)."""
    low = _NEW_PART_RE.sub(" ", (text or "").lower())
    low = _NEW_NOT_CONDITION_RE.sub(" ", low).replace("un-worn", "unworn")
    if _WTS_USED_RE.search(low):
        return "Used"
    if _WTS_UNWORN_RE.search(low):
        return "Unworn"
    return None


def _wts_year_month(line: str) -> tuple[Optional[int], bool]:
    """(year, has_month) of the watch in the line. A W-month (wood card) is not a month."""
    d = _read_line_date(line)
    return (d.year if d.year_written else None), d.has_month


def _wts_year_condition(year: Optional[int], has_month: bool, ref_year: int) -> Optional[str]:
    """Rule 4. Current year with a month -> Unworn, without -> none; the two years before
    -> none; ref_year - 3 or older -> Used; no year -> none."""
    if year is None:
        return None
    if year >= ref_year:
        return "Unworn" if has_month else None
    if year <= ref_year - 3:
        return "Used"
    return None


def wts_condition(line: str, section_condition: Optional[str] = None, ref_year: int = 2026) -> Optional[str]:
    """Condition of a WTS line: "Unworn", "Used" or None (not told)."""
    found = _wts_word_condition(line)
    if found:
        return found
    if _N_DATE.search(line or "") or _read_line_date(line).n_month:
        return "Unworn"
    year, has_month = _wts_year_month(line)
    if section_condition == "Unworn":
        return "Unworn"
    if section_condition == "Used":
        return None if (year is not None and year >= ref_year) else "Used"
    return _wts_year_condition(year, has_month, ref_year)


def extract_condition(content: str, mode: str, month_year: Optional[str] = None, ref_month: int = 1, ref_year: int = 2026) -> Optional[str]:
    """Extract and normalize condition from message text. WTS: see wts_condition (three states)."""
    if mode == "WTS":
        return wts_condition(content, None, ref_year)
    return _find_condition(content, WTB_CONDITIONS)


def extract_condition_from_line(line: str, section_condition: Optional[str] = None, mode: str = "WTS",
                                ref_year: int = 2026) -> Optional[str]:
    """Extract condition from a single watch line, falling back to section condition.
    section_condition comes from the section header ('Patek Used' -> 'Used').
    WTS: three states, see wts_condition. WTB: vocabulary is 'Only Unworn' / 'Can be Used';
    no per-line default, fall back to section_condition or None."""
    if mode == "WTS":
        return wts_condition(line, section_condition, ref_year)
    return _find_condition(line, WTB_CONDITIONS) or section_condition


def extract_location(content: str, sender_country: Optional[str], mode: str) -> Optional[str]:
    """Extract location country code.
    WTS: phone prefix with text override. WTB: phone prefix only."""
    if mode == "WTS":
        content_lower = content.lower()
        for country_code, patterns in WTS_LOCATION_PATTERNS.items():
            for pattern in patterns:
                if re.search(pattern, content_lower):
                    return country_code

    return sender_country


_LOCATION_CODES = {
    "hk": "HK", "hong kong": "HK", "hongkong": "HK",
    "us": "US", "usa": "US", "united states": "US",
    "uk": "UK", "united kingdom": "UK", "england": "UK",
    "eu": "EU", "europe": "EU",
    "de": "DE", "germany": "DE", "deutschland": "DE",
    "fr": "FR", "france": "FR",
    "it": "IT", "italy": "IT", "italia": "IT",
    "ch": "CH", "switzerland": "CH", "swiss": "CH",
    "ae": "AE", "dxb": "AE", "dubai": "AE", "uae": "AE", "emirates": "AE",
    "sg": "SG", "singapore": "SG",
    "jp": "JP", "japan": "JP",
    "cn": "CN", "china": "CN",
    "nl": "NL", "netherlands": "NL", "holland": "NL",
    "au": "AU", "australia": "AU",
    "ca": "CA", "canada": "CA",
    "kr": "KR", "korea": "KR",
    "th": "TH", "thailand": "TH",
    "vn": "VN", "vietnam": "VN",
    "ph": "PH", "philippines": "PH",
    "worldwide": "Worldwide", "any country": "Worldwide", "any location": "Worldwide",
}
# Longest-first so "hong kong" matches before "hk" would consume "h".
_LOCATION_TOKENS_SORTED = sorted(_LOCATION_CODES.keys(), key=len, reverse=True)
_LOCATION_TOKEN_PATTERN = r'\b(?:' + '|'.join(re.escape(t) for t in _LOCATION_TOKENS_SORTED) + r')\b'


def extract_location_remarks(content: str, mode: str) -> Optional[str]:
    """Location remarks written out (§6): 'Watch in Dubai' (WTS), 'Need in Miami,
    New York' (WTB), 'Ready Stock' for 'ready in HK'. Places and cities come from
    the editable list."""
    found = remark_rules.location_remarks(content, mode, _ACTIVE_REMARK_CONFIG)
    return ", ".join(found) if found else None


# Backward-compatible WTB helper (kept for _build_row callers)
def extract_wtb_location_remarks(content: str) -> Optional[str]:
    return extract_location_remarks(content, "WTB")


def normalize_remarks(content: str, mode: Optional[str] = None) -> str:
    """Remarks for a listing text (appendix A rules from the admin panel plus the
    numeric remarks built in code). Location remarks are added separately by
    extract_location_remarks."""
    return remark_rules.normalize_remarks(content, mode, _ACTIVE_REMARK_CONFIG, include_locations=False)


def format_timestamp(ts: datetime) -> str:
    """Format timestamp for CSV output: DD.MM.YY HH:MM:SS"""
    return ts.strftime("%d.%m.%y %H:%M:%S")


def _detect_section_condition(line: str, mode: str = "WTS") -> Optional[str]:
    """Detect condition from a brand section header line.
    WTS vocabulary: 'Unworn' / 'Used'. WTB vocabulary: 'Only Unworn' / 'Can be Used'.
    E.g., 'Patek Used ✨✨' -> 'Used' (WTS) or 'Can be Used' (WTB)."""
    raw_lower = (line or "").lower()
    cleaned = _clean_text(line).lower().strip()
    is_wtb = mode == "WTB"
    used_label = "Can be Used" if is_wtb else "Used"
    unworn_label = "Only Unworn" if is_wtb else "Unworn"
    if "\u4e8c\u624b" in raw_lower or re.search(r"(?<![\d.,])9\d\s*%", raw_lower):
        return used_label
    if "\U0001F195" in raw_lower:
        return unworn_label

    def has(*words: str) -> bool:
        return any(re.search(r'(?<![a-z0-9])' + re.escape(w) + r'(?![a-z0-9])', cleaned) for w in words)

    if has('like new'):
        return used_label
    if re.match(r'^like\s*$', cleaned):
        return used_label
    if has('unworn', 'brand new', 'bnib', 'nos', 'stickered', 'sticker', 'stickers', 'sealed', 'fresh', 'new'):
        return unworn_label
    if has('used', 'pre-owned', 'preowned', 'polished') or re.search(_SECOND_HAND, cleaned):
        return used_label
    return None


def _is_condition_header(line: str, mode: str, watch_index: dict) -> bool:
    """A line without watch and price that names a condition ("Sell new", "Like New conditions")
    is a section header for the lines below it."""
    return (bool(_detect_section_condition(line, mode)) and not _line_has_price(line)
            and not find_references(line, watch_index) and not _extract_ref_from_line(line))


def _is_stock_list_message(content: str) -> bool:
    """Detect if a message is a structured stock list (multi-line with watch reference lines).
    A stock list has either: brand headers + ref lines, OR enough ref lines (5+) without headers.
    Uses early termination for performance on large messages."""
    lines = content.split('\n')
    if len(lines) < 3:
        return False

    # Sample first 40 non-empty lines for quick detection
    brand_header_count = 0
    ref_line_count = 0
    sampled = 0
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        sampled += 1
        if detect_brand_header(stripped) is not None:
            brand_header_count += 1
        elif _extract_ref_from_line(stripped):
            ref_line_count += 1
        # Early success: brand header + refs
        if brand_header_count >= 1 and ref_line_count >= 3:
            return True
        # Early success: enough ref lines even without brand header (e.g. flat price lists)
        if ref_line_count >= 5:
            return True
        # Only check first 40 non-empty lines
        if sampled >= 40:
            break

    # With brand header: 3+ refs. Without: 5+ refs needed.
    if brand_header_count >= 1 and ref_line_count >= 3:
        return True
    if ref_line_count >= 5:
        return True
    return False


# --- Real references and message splitting (§3) ------------------------------

# Known brand reference formats — a token that is not in the catalog still counts
# as a reference when it has one of these shapes.
_BRAND_FORMAT_RES = [re.compile(p) for p in (
    r'^m?\d{5,6}[a-z]{1,6}(?:-\d{4})?$',                       # Rolex / Tudor: 126610ln, 228349rbr-0036, m79360n-0001
    r'^\d{4}(?:/\d{1,4})?[a-z]{1,3}(?:-\d{3})?$',              # Patek: 5711/1a-010, 5167a, 7118/1200r
    r'^\d{4}/\d{1,4}[a-z]{0,3}(?:-\d{3})?$',                   # Patek: 5980/60g, 3940/1
    r'^\d{5}[a-z]{2}(?:\.[a-z0-9]{2}\.[a-z0-9]{3,8}(?:\.\d{2})?)?$',  # AP: 15210or.oo.a056kb.01
    r'^rm\d{2,3}(?:-\d{2})?[a-z]{0,4}$',                       # Richard Mille
    r'^\d{4}v/\d{3}[a-z](?:-[a-z0-9]{4})?$',                   # Vacheron: 4300v/220g-h151
    r'^\d{3}\.\d{2}\.\d{2}\.\d{2}\.\d{2}\.\d{3}$',             # Omega
    r'^w[a-z]{3}\d{4}$|^w\d{7}$|^cr[a-z]{2}\d{4}$',            # Cartier
    r'^\d{3}\.[a-z]{2}\.\d{4}\.[a-z]{2}$',                     # Hublot
)]
_RM_TOKEN_RE = re.compile(r'(?<![A-Za-z0-9])RM\s?\d{2,3}(?:-\d{2})?(?![0-9])', re.IGNORECASE)


def _token_is_known_ref(tok: str, watch_index: dict) -> bool:
    t = tok.lower()
    for key in ("by_ws_code", "by_reference", "by_oem_ref"):
        if t in watch_index.get(key, {}):
            return True
    if ref_stem(t) in (watch_index.get("by_stem") or {}):
        return True
    nk = re.sub(r"[^a-z0-9]", "", t)
    if len(nk) >= 8 and nk in (watch_index.get("by_normkey") or {}):
        return True
    # Bare digits ('126334') only when that digit sequence is a catalog reference.
    if re.fullmatch(r'\d{4,6}', t) and t in (watch_index.get("by_digits") or {}):
        return True
    return any(rx.match(t) for rx in _BRAND_FORMAT_RES)


def find_references(line: str, watch_index: dict) -> list[str]:
    """Real references in one line, in order. Dates and numbers are never a
    reference (10-2026, 06/2026, 29/08/2026, N10/26, W10, 2025, prices); a token
    counts only when its stem is in the catalog or it matches a known brand
    format. References are found anywhere, also after 'Ref', 'Ref.', 'ref:'."""
    text = _normalize_hyphens(_clean_text(line))
    masked = _mask_prices_and_dates(text)
    refs: list[str] = []
    for m in _RM_TOKEN_RE.finditer(masked):
        tok = re.sub(r'\s+', '', m.group(0))
        if tok.lower() not in [r.lower() for r in refs]:
            refs.append(tok)
    for m in _REF_TOKEN_RE.finditer(masked):
        if m.start() > 0 and (masked[m.start() - 1].isalnum() or masked[m.start() - 1] in '/-.'):
            before = masked[:m.start()]
            # a list bullet ('-5212A', '--5212A') or a list number glued to the reference ('10.26331ST.OO...')
            # is no part of the reference (Dec 13: a bulleted and a numbered reference went unread)
            if not (re.search(r'(?:^|\s)-{1,3}$', before) or re.fullmatch(r'\W*\d{1,2}\.', before)):
                continue
        tok = m.group(0).rstrip('.-/')
        if not tok or len(re.sub(r'\D', '', tok)) < 3:
            continue
        if re.match(r'^rm', tok, re.IGNORECASE):
            continue  # handled above
        if refs and re.fullmatch(r'\d{5,7}u', tok, re.IGNORECASE):
            continue  # 'XY-01 N3/2026 120100U': USDT glued to the amount behind the reference, a price
        if _is_non_ref_token(tok, masked[m.end():]):
            continue
        if not _token_is_known_ref(tok, watch_index):
            glued = re.match(r'\d{1,2}\.(?=\d{4,}[A-Za-z])', tok) if m.start() == len(masked) - len(masked.lstrip()) else None
            if not (glued and _token_is_known_ref(tok[glued.end():], watch_index)):
                continue
            tok = tok[glued.end():]      # '10.26331ST.OO.1220ST.01': list number 10, then the reference
        if tok.lower() not in [r.lower() for r in refs]:
            refs.append(tok)
    if len(refs) > 1:
        # "79000 tiff n12 35500 unadj": the bare number after the reference is the price, even when the catalog
        # has a watch "35500" (it made the line "Ambiguous match: 79000, 35500").
        bare = [r for r in refs[1:] if re.fullmatch(r'\d{4,6}', r)]
        if bare:
            amount = _extract_price_from_line_basic(line)[0]
            price = _num(amount)
            refs = [r for r in refs if not (r in bare and price is not None and int(price) == int(r))]
    return refs


def _line_has_price(line: str) -> bool:
    t = _normalize_price_text(line)
    if extract_price(t)[0]:
        return True
    return bool(re.search(r'(?<![\w.,/\-])\d+(?:[.,]\d+)?\s?[kKmM](?![a-z])', t))


_SEG_YEAR_RE = re.compile(r"(?<![\d/])(?:19[5-9]\d|20[0-4]\d)(?!\d)|(?<![a-z0-9])[nw]\s?\d{1,2}(?![\d])|(?<!\d)\d{1,2}\s?/\s?(?:20)?\d{2}(?!\d)", re.I)
_SEG_SPLIT_RE = re.compile(r"\s*(?:[,;|]|\s/\s)\s*")
_SEG_STRIP_RE = re.compile(
    r"(?:hk\$|us\$|hkd|usdt?|eur|€|\$|£|aed|chf|sgd)?\s*:?\s*\d[\d.,']*\s?[km]?\s*(?:hkd|usdt?|usd|eur|€|aed|chf|sgd)?"
    r"(?:\s?y(?:ear)?s?)?(?![a-z])", re.I)


def _strip_prices_and_years(text: str, refs: list[str]) -> str:
    """The watch part of a priced line ('228238A Black 2024 Like New 510,000HKD' -> '228238A Black Like New'),
    used as context for the other priced lines of the same watch."""
    keep = text
    for i, r in enumerate(refs):
        keep = re.sub(re.escape(r), f"\x00{chr(65 + i)}\x00", keep, flags=re.I)
    keep = _SEG_STRIP_RE.sub(" ", keep)
    for i, r in enumerate(refs):
        keep = keep.replace(f"\x00{chr(65 + i)}\x00", r)
    return re.sub(r"\s{2,}", " ", keep).strip()


# a short model code the catalogue may not know: 'UP-01', 'XY12', 'AB-12-03' (not 'N4', 'W11', 'HKD360')
_SHORT_MODEL_RE = re.compile(
    r"(?<![\w$])(?!(?:hkd|usdt?|usd|eur|chf|gbp|aed|sgd|rmb|cny|hk|us)-?\d)[A-Za-z]{2,4}-?\d{2,3}(?:-\d{2})?(?![\w$])", re.I)


def _same_watch_segments(lines: list[str], ref_lines: dict, watch_index: dict) -> Optional[list[str]]:
    """One watch listed several times in one message, usually different years (Kenan, 25 Nov 2026):
        228238a champ 2019 hkd359k / 228238a champ 2022 hkd397k ...     (the reference on every line)
        5167A / 2013Y HKD534k / 2024Y HKD716k                           (the reference once, a year per line)
        5167A used full set 2013Y HKD534k, 2024Y HKD716k                (pieces of one line)
    -> one listing per priced line/piece, each with the watch's own lines (reference, header, remarks) as
    context. Two prices without their own year/reference ('126610LN / hkd 150k / usdt 19.2k': two
    currencies for one watch) stay ONE listing."""
    segs: list[tuple[int, str]] = []
    foreign = {i for i, f in enumerate(_foreign_flags(lines, watch_index)) if f}
    # a watch named in words right below the known watch's priced line, its price on the next line
    # ('XYZ 45mm steel tourbillon' / '$1,010,000 hkd Used 2019'): that price is the other watch's, not a second offer
    first_priced_ref = next((i for i in sorted(ref_lines) if _line_has_price(lines[i])), None)
    # a priced line naming something above the watch, whose own line holds its own price ('Nickname 2018
    # HKD:200100' / '126610LN ... 2017 HKD:150100', 'XY-01 2024 HKD:7000100' / ...): another watch's listing.
    # It stays a listing of its own, without this watch's lines (Dec 15: the pair became one offer of this
    # watch with the other line's year)
    alone: set[int] = set()
    if (first_priced_ref is not None and first_priced_ref == min(ref_lines)
            and _line_has_price(re.sub(r"(?<![\w.])\d{2}(?:[.,]\d)?\s?mm\b", " ",  # '41MM' is a size, no '41m' price
                                       _strip_ref_tokens(lines[first_priced_ref], ref_lines[first_priced_ref]), flags=re.I))):
        # the watch's own number in the line ('$126610ln grey' above '126610lv green'): a sibling of this watch
        family = {d for r in ref_lines[first_priced_ref] for d in re.findall(r"\d{4,}", str(r))}
        alone = {i for i in range(first_priced_ref) if i not in foreign and _line_has_price(lines[i])
                 and not any(d in lines[i] for d in family)
                 and (_has_reflike_token(lines[i]) or _SHORT_MODEL_RE.search(_clean_text(lines[i])) or any(
                     w.lower() not in _NOT_A_NAME_WORD for w in re.findall(r"[A-Za-z]{3,}", _clean_text(lines[i]))))}
        # all or nothing: a bare year and price among them ('2017y 340k usdt') belongs to a watch named further up
        if any(_line_has_price(lines[i]) and i not in foreign and i not in alone for i in range(first_priced_ref)):
            alone = set()
    if first_priced_ref is not None:
        for i in range(first_priced_ref + 2, len(lines)):
            above = lines[i - 1]
            if (i in ref_lines or (i - 1) in ref_lines or not _line_has_price(lines[i]) or _line_has_price(above)
                    or find_references(above, watch_index)
                    or (detect_brand_header(above) and not re.search(r"\d", above))):  # a brand name with a size or model number is no header
                continue
            words = [w for w in re.findall(r"[A-Za-z]{3,}", _clean_text(above)) if w.lower() not in _NOT_A_NAME_WORD]
            if len(words) >= 2 and re.search(r"\d|[A-Z]{2,}", above):
                foreign.update((i - 1, i))
    for i, line in enumerate(lines):
        if not _line_has_price(line) or i in foreign:
            continue
        pieces = [p for p in _SEG_SPLIT_RE.split(line) if p.strip()]
        priced = [p for p in pieces if _line_has_price(p)]
        if len(priced) >= 2 and all(_SEG_YEAR_RE.search(p) for p in priced):
            # leading pieces without a price belong to the first priced piece ("Patek 5167A, 2013Y HKD534k")
            lead = []
            for p in pieces:
                if _line_has_price(p):
                    break
                lead.append(p)
            first = True
            for p in pieces:
                if _line_has_price(p):
                    segs.append((i, " ".join(lead + [p]) if first and lead else p))
                    first = False
        else:
            segs.append((i, line))
    if len(segs) < 2:
        return None
    own = [(i, t) for i, t in segs if i not in alone]
    ref_of = {i: refs for i, refs in ref_lines.items()}
    with_ref = [bool(find_references(t, watch_index)) for _, t in own]
    with_year = [bool(_SEG_YEAR_RE.search(_strip_ref_tokens(t, ref_of.get(i, [])))) for i, t in own]
    if not (all(with_ref) or all(with_year)):
        return None
    seg_lines = {i for i, _ in segs}
    context = [l for i, l in enumerate(lines) if i not in seg_lines and i not in foreign and i not in alone]
    ref_text = next((t for (i, t), has in zip(own, with_ref) if has), None)
    watch_part = _strip_prices_and_years(ref_text, ref_of.get(own[with_ref.index(True)][0], [])) if ref_text else ""
    out = [t for i, t in segs if i in alone]
    for (i, t), has in zip(own, with_ref):
        parts = list(context)
        if not has and watch_part and not any(watch_part in c for c in context):
            parts.append(watch_part)
        parts.append(t)
        out.append("\n".join(parts))
    return out


def _strip_ref_tokens(text: str, refs: list[str]) -> str:
    for r in refs:
        text = re.sub(re.escape(r), " ", text, flags=re.I)
    return text

# A token on a priced line that looks like a reference the catalogue does not know ("Q357842J", "5277BR/12/9V6").
_REFLIKE_RE = re.compile(
    r"(?<![\w$])(?=[\w./\-]*\d[\w./\-]*\d[\w./\-]*\d)(?=[\w./\-]*[A-Za-z])[A-Za-z0-9][\w./\-]{4,}|(?<![\d.+])\d{8,}(?![\d.])")
_NOT_REF_TOKEN_RE = re.compile(
    r"^(?:(?:hk\$?|hkd|usdt?|usd|eur|aed|chf|sgd|rmb|cny)?[\d.,]+(?:k|m)?(?:hkd|usdt?|usd|eur|aed|rmb|cny|u)?"
    r"|[nw]\d{1,2}(?:[/.\-]\d{2,4})?|\d{2,4}(?:y|yr|yrs)|\d{1,2}[/.\-]\d{2,4}"
    # "Mar-2026", "Sept.2025" (a date) and "50TH2022" (an anniversary edition and its year)
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*[/.\-]?\d{2,4}|\d{1,3}(?:st|nd|rd|th)\d{0,4})$", re.I)


# A word glued to an amount by a full stop ('full set.11700USD', 'base film.6300USD') is a sentence end, not a
# reference: split before matching (Dec 2026: such continuation lines were dropped as another watch's line, and
# the listing lost its year and price).
_WORD_DOT_AMOUNT_RE = re.compile(r"(?<![\w.])([A-Za-z]{2,})\.(?=\d)")


# Dates and quantities glued to words: '2023fullset', '2026/N12', '2015-18naked', 'Used12/2019', 'N11X2' (month 11,
# two pieces). Once a year (1950-2049) and an N/W month are taken out, fewer than three digits are left: no
# reference (Dec 2026: such a line under the watch was dropped as another watch's line, with its price and year).
_YEAR_IN_TOKEN_RE = re.compile(r"(?<!\d)(?:19[5-9]\d|20[0-4]\d)(?!\d)")
_MONTH_IN_TOKEN_RE = re.compile(r"(?<![a-z])[nw]\d{1,2}(?!\d)", re.I)


def _date_or_quantity_token(token: str) -> bool:
    if re.match(r"[A-Za-z]{1,2}(?:19|20)\d\d", token):
        return False          # 'IW2020A': a short letter prefix in front of the digits is a reference
    rest = _MONTH_IN_TOKEN_RE.sub(" ", _YEAR_IN_TOKEN_RE.sub(" ", token))
    if sum(c.isdigit() for c in rest) >= 3:
        return False
    return rest != token or bool(re.fullmatch(r"[nw]\d{1,2}x\d{1,2}", token, re.I))


def _has_reflike_token(line: str) -> bool:
    text = _WORD_DOT_AMOUNT_RE.sub(r"\1. ", _normalize_hyphens(_clean_text(line)))
    text = _COND_GLUED_AMOUNT_RE.sub(r"\1 ", text)
    for m in _REFLIKE_RE.finditer(text):
        token = m.group(0).strip("./-")
        if _NOT_REF_TOKEN_RE.match(token) or _date_or_quantity_token(token):
            continue
        return True
    return False


_BARE_REF_NUMBER_RE = re.compile(r"(?<![\w.,$/\-])(?:\d{5,8}[A-Za-z]{0,3}|\d{2,3}\.\d{3}|(?!(?:19[5-9]|20[0-4])\d)\d{3,4}(?!\w))(?![\w.,/\-]*\d)(?![kKmM]\b)")


_HYPHEN_DIGITS_REF_RE = re.compile(r"(?<![\w.,$/])-?\d{3,5}-\d{2,3}(?:[-/]\d{1,3})*(?![\w])(?!\s?%)")


_WRITTEN_YEAR_RE = re.compile(r"(?<![\w.])(?:(?:19|20)\d\d|\d{2}|\d{3}(?=\s?years?(?![a-z])))\s?(?:y|yr|yrs|year|years)(?![a-z])", re.I)


_AMOUNT_WITH_CURRENCY_RE = re.compile(
    r"(?<![\w.,/\-])\d[\d.,]*[ \t]?[km]?[ \t]?(?:hkd|usdt|usd|eur|aed|rmb|cny|chf|sgd|gbp)(?![a-z])"
    # not when the currency is the prefix of the amount behind it ('103558  HKD1,871,000')
    r"(?![ \t]*[:=]?[ \t]*\d[\d.,]*(?:[ \t]?[km])?(?![\d.,a-z]))", re.I)


# 'ABCDEF03GHIJK-A', 'XY8ABC' (Dec 15: a one-digit capitals model code, its year and condition went to the
# known watch above it)
_CAPS_CODE_RE = re.compile(r"(?<![\w])(?:[A-Z]{2,}\d{2,}[A-Z]{2,}[A-Z0-9\-]*|[A-Z]{1,3}\d[A-Z]{3,})(?![\w])")
_LEADING_BARE_REF_RE = re.compile(r"^[\W_]*(\d{5,8})(?=\s)")


_RETAIL_WORD_RE = re.compile(r"retail|(?<![a-z])(?:rrp|msrp|list\s*price|price|retail\s*price)(?![a-z])", re.I)


def _bare_ref_name_line(line: str, watch_index: dict) -> bool:
    """'999999 green floral jub': one bare reference number and words, no price, no date - an unknown watch's
    reference line whose price and date come on the line(s) below."""
    if not line.strip() or detect_brand_header(line) or find_references(line, watch_index) or _line_priced(line):
        return False
    if _RETAIL_WORD_RE.search(line):
        return False                    # 'HK retail 188500', 'RRP 99000': a list price, no reference (Dec 14 replay)
    if extract_year_from_line(line) or extract_month_year_from_text(line):
        return False
    text = _clean_text(line)
    nums = re.findall(r"(?<![\w.])\d[\d.,]*", text)
    return (len(nums) == 1 and bool(re.fullmatch(r"\d{5,8}", nums[0]))
            and bool(re.search(r"[A-Za-z]{3,}", text)))


_DIAL_CODE_REF_RE = re.compile(r"(?<![\w.,$/\-])\d{5,6}[A-Za-z]{0,4}-\d{4}(?![\w\-])")


def _has_foreign_ref_token(line: str) -> bool:
    """The line carries a reference of its own that the catalogue does not know: a letter+digit token
    ('31693/206G-8738', 'HPI01784') or a bare reference number left once prices and dates are masked out
    ('336259 2024 new 1.32m hkd', '140.032 22y HKD:640000', '6006405, 2014 ...')."""
    line = _WRITTEN_YEAR_RE.sub(" ", line)       # '2025year', '22years', '18y' are years, not references
    if _has_reflike_token(line) or _RM_TOKEN_RE.search(_normalize_hyphens(_clean_text(line))):
        return True
    # 'Some Maker ABCDEF03GHIJK-A': a model code in capitals with digits inside (fewer digits than _REFLIKE_RE wants)
    if _CAPS_CODE_RE.search(_clean_text(line)):
        return True
    # '999999 green jub n10 123100', '999999 NOS N7 101000 -20%': a bare number leads the line and the rest of
    # the line is a complete price - the leading number is that watch's reference, not a second price
    lead = _LEADING_BARE_REF_RE.match(_clean_text(line))
    if lead and _BARE_REF_NUMBER_RE.match(lead.group(1)):
        rest = _clean_text(line)[lead.end():]
        if re.search(r"[A-Za-z]", rest) and _line_priced(rest) and re.search(r"\d{4,}|\d\s?[km]\b", rest, re.I):
            return True
    # Rolex style reference + dial code, '128348-0037', '279384-0017': a reference the catalogue does not know
    # by this spelling (a line the catalogue knows exactly is never asked here)
    if _DIAL_CODE_REF_RE.search(_normalize_hyphens(_clean_text(line))):
        return True
    # Ulysse Nardin style, '1713-139', '266-66-3/42': digit groups joined by hyphens
    if _HYPHEN_DIGITS_REF_RE.search(_mask_prices_and_dates(_normalize_hyphens(_clean_text(line)))):
        return True
    # '618000hkd 78800USDT': two prices written one behind the other, no reference among them
    masked = _mask_prices_and_dates(_AMOUNT_WITH_CURRENCY_RE.sub(" ", _normalize_hyphens(_clean_text(line))))
    # A bare number is a reference only when the line has its price elsewhere ('*11.200*' or '124060' alone
    # is the price of the line above).
    return any(_line_has_price(masked[:m.start()] + " " + masked[m.end():] + " " + line.replace(m.group(0), " "))
               for m in _BARE_REF_NUMBER_RE.finditer(masked))


def _is_foreign_listing_line(line: str, watch_index: dict) -> bool:
    """A line that is another watch's listing: no catalogue reference, but a reference of its own and a
    price or a year. Such a line never donates year, month, price, condition or remarks to a neighbour."""
    if detect_brand_header(line) or find_references(line, watch_index):
        return False
    if not _has_foreign_ref_token(line):
        return False
    return _line_priced(line) or bool(extract_year_from_line(line) or extract_month_year_from_text(line))


def _foreign_flags(lines: list[str], watch_index: dict) -> list[bool]:
    """Per line: is it another, unknown watch's (see _is_foreign_listing_line)? A line without a reference of
    its own right behind such a line carries that watch's own date, price or condition ('Jacob & Co
    CA100.40.AB / N8/26, New, HKD 2.48M') and is foreign with it."""
    def continues(l: str) -> bool:
        return bool(l.strip() and not detect_brand_header(l) and not find_references(l, watch_index)
                    and (_line_priced(l) or extract_year_from_line(l) or extract_month_year_from_text(l)))

    flags: list[bool] = []
    # an unknown watch's reference line, a remark line or two, then its price ('PAM00911 / used full set / hkd
    # 70500'): the whole run is that watch's - the remark lines carry its condition, the price is its price
    run: set[int] = set()
    for i, l in enumerate(lines):
        if (i not in run and l.strip() and not detect_brand_header(l) and not find_references(l, watch_index)
                and (_has_foreign_ref_token(l) or _bare_ref_name_line(l, watch_index)) and not continues(l)):
            for j in range(i + 1, min(i + 3, len(lines) - 1) + 1):
                lj = lines[j]
                if (not lj.strip() or detect_brand_header(lj) or find_references(lj, watch_index)
                        or _has_foreign_ref_token(lj)):
                    break
                if continues(lj):
                    run.update(range(i, j + 1))
                    break
    for i, l in enumerate(lines):
        foreign = _is_foreign_listing_line(l, watch_index) or i in run
        if not foreign and flags and flags[-1] and continues(l):
            foreign = True
        # the unknown watch's own line may carry no price or year: they come on the line below it
        if (not foreign and not detect_brand_header(l) and not find_references(l, watch_index)
                and (_has_foreign_ref_token(l) or _bare_ref_name_line(l, watch_index))
                and i + 1 < len(lines) and continues(lines[i + 1])):
            foreign = True
        flags.append(foreign)
    return flags


def without_foreign_lines(text: str, watch_index: dict) -> str:
    """``text`` without the lines of other, unknown watches (see _is_foreign_listing_line). Only when the
    listing holds a catalogue reference line - a text without one is returned unchanged (it is routed to
    'not in database' as it is)."""
    lines = text.split("\n")
    if len(lines) < 2:
        return text
    real = [l for l in lines if l.strip() and not detect_brand_header(l) and find_references(l, watch_index)]
    if not real:
        return text
    drop = _foreign_flags(lines, watch_index)
    kept = [l for l, d in zip(lines, drop) if not d]
    return "\n".join(kept) if len(kept) < len(lines) else text


def _line_priced(line: str) -> bool:
    return _line_has_price(line) or bool(find_discount(line)) or bool(extract_price_from_line(line)[0])


_CASE_SIZE_RE = re.compile(r"(?<![\w.,])\d{2}(?:[.,]\d)?\s?mm(?![a-z])", re.I)


def own_listing_lines(text: str, watch_index: dict) -> str:
    """Price and remarks belong to their own line only (discount test, Nov 2026). A message with ONE known
    reference and other priced lines whose reference the catalogue does not know
    ('5277BR/12/9V6 N11 175,700 -38%' / '35800-0001 N9 11,000'): the listing is the known reference's line,
    the price lines it needs below it and the unpriced header lines directly above it - never the other lines."""
    lines = [l for l in text.split("\n") if l.strip()]
    if len(lines) < 2:
        return text
    # '41MM' / '40 mm' is the case size, no 41 million: a size alone never makes a line priced (Dec 14 replay:
    # 'AP 15513BA 41MM' looked priced, so its own price line below was taken for another watch's listing)
    priced = {i for i, l in enumerate(lines) if _line_priced(_CASE_SIZE_RE.sub(" ", l))}
    if len(priced) < 2:
        return text
    ref_idx = [i for i, l in enumerate(lines) if not detect_brand_header(l) and find_references(l, watch_index)]
    if len(ref_idx) != 1:
        return text
    r = ref_idx[0]
    # the catalogue reference of a 'Bvlgari 103149' line is no price: its price is on the line below
    if r in priced and not _line_priced(_strip_ref_tokens(lines[r], find_references(lines[r], watch_index))):
        priced.discard(r)
    end = r
    if r not in priced:
        below = sorted(i for i in priced if i > r)
        if not below:
            return text
        end = below[0]
    start = r
    while start > 0 and (start - 1) not in priced:
        start -= 1
    others = [i for i in priced if not start <= i <= end]
    def _foreign_pair(i: int) -> bool:
        # reference on one line, price on the line below ('116334 Silver Index Oys 2014' / '$62,500 PVC'): a
        # priced line whose line above is an unpriced, unknown reference number belongs to that other watch
        # The unknown reference may sit two lines up, a condition/year line between ('2  999999 Green' / 'USED
        # 2010' / 'HKD 50,000'): Dec 13, a numbered table gave its price and year to the next, known watch.
        for j in range(i - 1, max(i - 3, -1), -1):
            if j in priced or j in ref_idx or detect_brand_header(lines[j]):
                return False
            above = _WRITTEN_YEAR_RE.sub(" ", lines[j])
            masked = _mask_prices_and_dates(_normalize_hyphens(_clean_text(above)))
            if _BARE_REF_NUMBER_RE.search(masked) and not _line_priced(masked):
                return True
        return False

    def _named_watch_above(i: int) -> bool:
        # 'JLC Used Atmos du Millenaire Marqueterie 500k usdt': a priced line above the known watch that names a
        # watch of its own in words (no reference the catalogue knows) is that other watch's line
        # Below the known watch too, once its own line holds its price ('RM011 New HKD 2m' / 'Some Maker Grand
        # Sport Split Seconds 2019 like new USDT 200k': Dec 13, that year became the RM's year).
        if (start <= i <= end) or (i > end and r not in priced) or find_references(lines[i], watch_index):
            return False
        words = [w for w in re.findall(r"[A-Za-z]{3,}", _clean_text(lines[i])) if w.lower() not in _NOT_A_NAME_WORD]
        return len(words) >= 4

    def _bare_ref_line(i: int) -> bool:
        # 'Bvlgari 101910': a name and one bare reference number, no currency or k/m - an unknown watch's
        # reference line (its price is the line below), not a price. A table's row number ('3<tab>999999 Green',
        # '3. 999999 Green') is no second number.
        l = re.sub(r"^\s*\d{1,2}(?:[.)]\s+|\t)", "", lines[i])
        if find_references(l, watch_index) or _AMOUNT_WITH_CURRENCY_RE.search(l) or re.search(r"[%$€£]|\d\s?[km]\b", l, re.I):
            return False
        nums = re.findall(r"(?<![\w.])\d[\d.,]*", _clean_text(l))
        return len(nums) == 1 and bool(_BARE_REF_NUMBER_RE.search(l)) and bool(re.search(r"[A-Za-z]{3,}", l))

    def _named_watch_line_above(i: int) -> bool:
        # 'XYZ 45mm steel tourbillon' / '$1,010,000 hkd Used 2019' below the known watch's own priced line: a watch
        # named in words (no reference the catalogue knows), its price on the next line (Dec 14 weekly check)
        if r not in priced or i <= end or i - 1 in priced or i - 1 == r:
            return False
        above = lines[i - 1]
        if find_references(above, watch_index) or detect_brand_header(above):
            return False
        words = [w for w in re.findall(r"[A-Za-z]{3,}", _clean_text(above)) if w.lower() not in _NOT_A_NAME_WORD]
        return len(words) >= 2 and bool(re.search(r"\d|[A-Z]{2,}", above))

    def _complete_other_listing(i: int) -> bool:
        # The known watch's own line holds its price, and this line is a whole listing of its own: a price, a
        # date or condition, and a name or model token ('New XY-01 N3/2026 Usdt:810,000' above 'Used RM011 ...
        # usdt:210000': Dec 14, the RM got the other line's month and year). A bare '2019y Used Usdt 30100' has
        # no name: it is a continuation line, not another watch.
        if r not in priced or start <= i <= end:
            return False
        l = lines[i]
        if not _line_has_price(l):      # '( BRAND NEW ) (40MM)' is a header, its 40 no price
            return False
        if not (extract_year_from_line(l) or extract_month_year_from_text(l) or _CONDITION_WORD_RE.search(l)):
            return False
        rest = _mask_prices_and_dates(_normalize_hyphens(_clean_text(_WRITTEN_YEAR_RE.sub(" ", l))))
        rest = _CONDITION_WORD_RE.sub(" ", rest)
        return any(t.lower() not in _NOT_A_NAME_WORD and not re.fullmatch(r"\d{2}\s?mm", t, re.I)
                   for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]+", rest))

    if not any(_has_foreign_ref_token(lines[i]) or _foreign_pair(i) or _named_watch_above(i) or _bare_ref_line(i)
               or _complete_other_listing(i) or _named_watch_line_above(i) for i in others):
        return text
    return "\n".join(lines[start:end + 1])


def _watch_price_pairs(lines: list[str], ref_lines: dict, watch_index: Optional[dict] = None) -> Optional[list[str]]:
    """Two-line format: the watch (reference, dial, month) on one line and its price on the line BELOW,
    two or more times ('126508 green W11 / Hk$640k / 126508 YML W9 / Hk$495k'; the same reference with
    two dials). One listing per pair - the price of the line below, never the line above. The headers above
    the first pair rule every pair; a section header between two pairs ('USED Rolex', '[PP]') rules the
    pairs below it."""
    pairs: list[tuple[int, list[str]]] = []
    used: set[int] = set()
    for i, line in enumerate(lines[:-1]):
        nxt = lines[i + 1]
        if (i in ref_lines and not _line_has_price(line) and (i + 1) not in ref_lines
                and _line_has_price(nxt) and not _has_reflike_token(nxt)):
            pairs.append((i, [line, nxt]))
            used.update((i, i + 1))
    if len(pairs) < 2 or any(i not in used for i in ref_lines):
        return None
    first = min(i for i in used)
    running = [l for i, l in enumerate(lines[:first]) if not _line_has_price(l)]
    starts = dict(pairs)
    out: list[str] = []
    i = first
    while i < len(lines):
        if i in starts:
            out.append("\n".join(running + starts[i]))
            i += 2
            continue
        l = lines[i]
        if (watch_index is not None and not _line_has_price(l)
                and (detect_brand_header(l) is not None or _is_condition_header(l, "WTS", watch_index))):
            running.append(l)
        i += 1
    return out


def _refs_then_prices(lines: list[str], ref_lines: dict) -> Optional[tuple[str, list[str]]]:
    """References first, prices after (Kenan, 28 Nov 2026):
        15551ST.ZZ.1356ST.06
        15551ST.ZZ.1356ST.04
        205,000 Aed
        255,000 aed
        New 2026
    Two or more reference lines without a price, directly followed by the price lines (no reference on them).
    The same number of references and prices: matched in order (1st reference = 1st price, ...), the other
    lines ("New 2026", a header) belong to every offer. A different number: ("review", one text per reference
    without any price) - never guessed."""
    refs = sorted(ref_lines)
    if len(refs) < 2 or refs != list(range(refs[0], refs[0] + len(refs))):
        return None
    if any(_line_has_price(lines[i]) for i in refs):
        return None
    priced = [i for i, l in enumerate(lines) if i not in ref_lines and _line_has_price(l)]
    end = refs[-1]
    if not priced or priced != list(range(end + 1, end + 1 + len(priced))):
        return None
    if any(_has_reflike_token(lines[i]) for i in priced):
        return None
    taken = set(refs) | set(priced)
    before = [l for i, l in enumerate(lines) if i not in taken and i < refs[0]]
    after = [l for i, l in enumerate(lines) if i not in taken and i > end]
    if len(priced) != len(refs):
        return "review", ["\n".join(before + [lines[r]] + after) for r in refs]
    return "blocks", ["\n".join(before + [lines[r], lines[p]] + after) for r, p in zip(refs, priced)]


def _block_list_offers(content: str, watch_index: dict) -> Optional[list[str]]:
    """Block lists (Kenan, 26 Nov 2026): the watch on one line (no price), below it one line per piece:
        5968G-001 (Blue)
        Naked   HKD 950,000
        2023y   HKD 995,000
    A line without a reference belongs to the watch line ABOVE it, up to the next watch line or an empty
    line - never to the watch below. Every priced line is its own offer (watch line + that one line), so year,
    price and remark come only from that line. Only used when a watch has two or more such lines (one line
    per watch is the two-line format of _watch_price_pairs)."""
    raw = content.split("\n")
    blocks: list[tuple[str, list[str], list[str], list[str]]] = []   # (watch line, unpriced lines under it,
    cur = None                                                         #  priced lines, headers in force)
    context: list[str] = []

    def header_like(l: str) -> bool:
        return detect_brand_header(l) is not None or _is_condition_header(l, "WTS", watch_index)

    for line in raw:
        if not line.strip():
            cur = None
            continue
        is_ref = not detect_brand_header(line) and bool(find_references(line, watch_index))
        if is_ref:
            if _line_has_price(line):
                return None                    # a priced reference line: an ordinary list, not block lists
            cur = (line, [], [], list(context))
            blocks.append(cur)
        elif cur is None:
            # header above the first watch, or a new section header between two watches ('USED Rolex')
            if not _line_has_price(line) and (not blocks or header_like(line)):
                context.append(line)
        elif _line_has_price(line):
            cur[2].append(line)
        elif not cur[2]:
            cur[1].append(line)                # remark line between watch and its first price line
        elif header_like(line):
            context.append(line)               # a section header ends the watch above and rules the ones below
            cur = None
        else:
            cur[2][-1] += "\n" + line          # unpriced line under a price line: part of that piece
    if len(blocks) < 2 or not all(b[2] for b in blocks) or max(len(b[2]) for b in blocks) < 2:
        return None
    out = []
    for watch, pre, items, heads in blocks:
        for item in items:
            out.append("\n".join(heads + [watch] + pre + [item]))
    return out


def split_message_into_listings(content: str, watch_index: dict) -> tuple[str, list[str]]:
    """Split a message into listings (§3), each holding only its own watch's lines: lines of another,
    unknown watch (own reference + price/year) never end up in a listing (Dec 2026: 2022 from the line of a
    different watch two lines above)."""
    kind, texts = _split_message_raw(content, watch_index)
    if kind == "list":
        return kind, texts
    out: list[str] = []
    for t in texts:
        clean = without_foreign_lines(t, watch_index)
        if len(texts) > 1 and clean is not t and not any(_line_priced(l) for l in clean.split("\n")) \
                and any(_line_priced(l) for l in t.split("\n")):
            continue          # one of several blocks whose only price was another watch's line
        # A lone watch whose own line has no price stays a (price-less) listing: the price of another
        # watch's line is never its price.
        out.append(clean)
    return kind, out or [without_foreign_lines(t, watch_index) for t in texts]


_DATE_ONLY_LINE_RE = re.compile(
    r"^[\W_]*(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*|date\s*[:\-]?\s*|updated?\s*[:\-]?\s*|stock\s*list\s*|list\s*)*"
    r"(?:\d{1,2}[/.\-]\d{1,2}[/.\-](?:19|20)?\d{2}|(?:19|20)\d{2}[/.\-]\d{1,2}[/.\-]\d{1,2})"
    r"(?:[ ,T]+\d{1,2}:\d{2}(?::\d{2})?\s?(?:[ap]m)?)?[\W_]*$", re.I)


def drop_date_header_lines(text: str) -> str:
    """The dealer's posting date at the top of a list ('7/12/2026', '2026/12/02', 'Mon 08.12.2026') is
    the date of the message, never the production date of a watch: a line that is only a full date is
    removed (when other lines remain)."""
    lines = text.split("\n")
    if len(lines) < 2:
        return text
    kept = [l for l in lines if not _DATE_ONLY_LINE_RE.match(l.strip())]
    return "\n".join(kept) if kept and len(kept) < len(lines) else text


_CONDITION_WORD_RE = re.compile(r"(?<![a-z])(?:new|used|unworn|nos|mint|like\s*new|pre-?owned|brand\s*new)(?![a-z])", re.I)
_NOT_A_NAME_WORD = {
    "hkd", "usdt", "usd", "eur", "aed", "chf", "sgd", "gbp", "new", "used", "like", "full", "set", "box", "card",
    "year", "only", "watch", "naked", "nos", "papers", "paper", "brand", "unworn", "mint", "sealed", "stock",
}


# words around a price that name no watch ('Our price: $54,100 (price is negotiable)')
_PRICE_TALK_WORD = {
    "our", "your", "the", "for", "and", "with", "price", "prices", "negotiable", "nego", "net", "contact", "details",
    "discount", "offer", "available", "asking", "best", "final", "special", "deal", "fixed", "cash", "firm",
    "retail", "wholesale", "sale", "sell", "selling", "wts", "wtb", "now", "today", "call", "please", "plz",
}


_VINTAGE_YEAR_RE = re.compile(r"(?<![\w.])19[5-9]\d\s?(?:y|yr|year)?(?![\w.])", re.I)


def _is_unreferenced_full_listing(line: str, watch_index: dict) -> bool:
    """A line that is a whole listing of its own - a price, a year or month, and a description of at least two
    words - without any reference the catalogue knows. Two words, so '2022 hkd 320k' (one more price of the
    watch above) and 'Used 2021 hkd 90k' are not."""
    if detect_brand_header(line) or find_references(line, watch_index) or not _line_has_price(line):
        return False
    words = [w for w in re.findall(r"[A-Za-z]{3,}", _clean_text(line)) if w.lower() not in _NOT_A_NAME_WORD]
    if not (extract_year_from_line(line) or extract_month_year_from_text(line) or _VINTAGE_YEAR_RE.search(line)):
        # no date: a watch named in three words or more ('Used Maker Enamel Tourbillon naked 400k hkd', Dec 15:
        # such lines under a priced Rolex line gave it their price and a 1993 year)
        return len([w for w in words if w.lower() not in _PRICE_TALK_WORD]) >= 3
    return len(words) >= 2


_FORM_FIELD_RE = re.compile(r"^[\W_]*(?:year|condition|price|reference|ref)\s*:", re.I)
_LIST_MARKER_RE = re.compile(r"^[\W_]*\d{1,2}(?:[.)]\s*|\t\s*|\s+)(?=\S)")


def _each_ref_line_priced_below(lines: list[str], ref_lines: dict) -> bool:
    """Block format, one block per piece: two or more reference lines without a price, each followed by its
    own price line before the next reference line ('999999GV Blue' / 'NEW N10/21' / 'HKD 117,100' /
    '999999GV Black' / 'NEW N9/2016' / 'HKD 80,100'). Each block is its own offer, also when the blocks share
    one reference (Dec 17: two dials of one reference became one offer, month of one, year of the other)."""
    idx = sorted(ref_lines)
    if len(idx) < 2 or any(_line_has_price(lines[i]) for i in idx):
        return False
    if any(_FORM_FIELD_RE.match(l) for l in lines):
        return False      # a form ('Year: 2024' / 'Price: €89,100') and the dealer's own words below: one piece
    ends = idx[1:] + [len(lines)]
    return all(any(_line_has_price(lines[j]) for j in range(a + 1, b)) for a, b in zip(idx, ends))


def _unknown_watch_name_line(line: str) -> bool:
    """'3	999999 Green Roman Oys', 'XY1234AB titanium': the name line of a watch the catalogue does not know (a
    reference-like token or a bare reference number, behind an optional list number), no price, no date."""
    rest = _LIST_MARKER_RE.sub("", line, count=1)
    if _line_has_price(rest) or extract_year_from_line(rest) or extract_month_year_from_text(rest):
        return False
    text = _clean_text(rest)
    return _has_reflike_token(rest) or bool(re.match(r"[\W_]*\d{5,8}[A-Za-z]{0,3}\s+[A-Za-z]{3,}", text))


def _unknown_block_above_one_watch(lines: list[str], ref_lines: dict) -> Optional[list[str]]:
    """One known watch in block format next to whole blocks of watches the catalogue does not know ('3 999999
    White Roman Oys' / 'USED 2012' / 'HKD 61,100' / '4 116400GV Blue' / 'NEW N10/21' / 'HKD 117,100'): one
    listing per block. The Dec 17 fix only cut this when two or more known blocks followed; with one, the
    message was read as a single listing and the known watch took the year, price or condition of an unknown
    block above or below it (Dec 19 audit: 116400GV Blue stored 2012, its own block says N10/21).

    A block starts at the known reference line or at an unknown watch's name line, once the block before it
    has its price. Lines above the first block (a 'Stock list' header) go with it; a trailing piece without a
    price stays with the block above."""
    idx = sorted(ref_lines)
    if len(idx) != 1:
        return None
    r = idx[0]
    if _line_has_price(lines[r]) or not any(_line_has_price(l) for l in lines[r + 1:]):
        return None
    if any(_FORM_FIELD_RE.match(l) for l in lines):
        return None
    starts: list[int] = []
    priced = False
    for k, line in enumerate(lines):
        has_price = _line_has_price(line)
        if (k == r or (not has_price and _unknown_watch_name_line(line))) and (not starts or priced):
            starts.append(k)
            priced = False
        if has_price:
            priced = True
    if r not in starts or len(starts) < 2:
        return None
    blocks = [lines[a:b] for a, b in zip([0] + starts[1:], starts[1:] + [len(lines)])]
    if not any(_line_has_price(l) for l in blocks[-1]):
        blocks[-2:] = [blocks[-2] + blocks[-1]]
    if len(blocks) < 2:
        return None
    return ["\n".join(b) for b in blocks]


_HEADER_WORDS = frozenset(
    "stock ready list price prices used unworn worn full sets available collection watch watches hong kong dubai "
    "incoming arrival arrivals today offer offers sale sell selling only brand fresh update updated best deal deals "
    "with from this week special stickers sticker complete papers located shipping cash usdt".split())


def _named_price_blocks(lines: list[str], ref_lines: dict, watch_index: dict) -> Optional[list[str]]:
    """Block list whose watches are written by name: 'F.P.Journe Elegante Titalyt 48mm Black' / 'N12-2026' /
    'USDT198k' / 'F.P.Journe LineSport Yellow' / '2022y Used' / 'HKD1.62m'. The other splitters look for catalogue
    references, so such a message was one listing with the price of one watch and the year of another (Dec 22
    audit: the Elegante stored at the LineSport's HKD 1.62m).

    Strict: a name line without a price starts a block, every block has exactly one price line and that line names
    no watch. Two or more blocks, else None and the message is split as before."""
    if any(_FORM_FIELD_RE.match(l) for l in lines):
        return None

    def is_name(i: int, line: str) -> bool:
        if extract_year_from_line(line) or extract_month_year_from_text(line):
            return False
        if i in ref_lines or _unknown_watch_name_line(line):
            return True
        brand = detect_brand_from_content(line)
        if not brand:
            return False
        # 'F.P.Journe LineSport Yellow' names a model, 'PATEK PHILIPPE' / 'Rolex ready stock' is a header
        known = set(re.findall(r"[a-z]{4,}", brand.lower())) | _HEADER_WORDS
        return any(w not in known for w in re.findall(r"[a-z]{4,}", _clean_text(line).lower()))

    head: list[str] = []
    blocks: list[list[str]] = []
    prices = 0
    for i, line in enumerate(lines):
        if _line_has_price(line):
            if not blocks or prices or i in ref_lines or _has_reflike_token(line) or detect_brand_from_content(line):
                return None
            blocks[-1].append(line)
            prices = 1
        elif is_name(i, line):
            if blocks and not prices:
                return None
            blocks.append([line])
            prices = 0
        elif blocks:
            if detect_brand_header(line) or _is_condition_header(line, "WTS", watch_index) and prices:
                return None      # a section header between two blocks: the other splitters know those
            blocks[-1].append(line)
        else:
            head.append(line)
    if len(blocks) < 2 or not prices:
        return None
    return ["\n".join(head + b) for b in blocks]


def _split_message_raw(content: str, watch_index: dict) -> tuple[str, list[str]]:
    """Decide how a message splits into listings (§3).

    Counts the real references first:
      * 0 or 1 reference → the whole message is one listing ("single").
      * several references, each with a price on its own line → line by line ("list").
      * several references, prices on separate lines → blocks: each new reference
        starts a new watch; lines after a block's price go to the next block
        ("blocks").
    Returns (kind, texts).
    """
    lines = [l for l in content.split('\n') if l.strip()]
    ref_lines: dict[int, list[str]] = {}
    distinct: list[str] = []
    for i, line in enumerate(lines):
        if detect_brand_header(line):
            continue
        refs = find_references(line, watch_index)
        if refs:
            ref_lines[i] = refs
            for r in refs:
                # dotted references (Omega 310.30.42.50.01.002 / 310.60.42.50.01.001) share a stem but are different watches
                st = r.lower() if r.count(".") >= 3 else ref_stem(r)
                if st not in distinct:
                    distinct.append(st)
    block_offers = _block_list_offers(content, watch_index)
    if block_offers:
        return "blocks", block_offers
    in_order = _refs_then_prices(lines, ref_lines)
    if in_order:
        return in_order
    pairs = _watch_price_pairs(lines, ref_lines, watch_index)
    if pairs:
        return "blocks", pairs
    named = _named_price_blocks(lines, ref_lines, watch_index)
    if named:
        return "blocks", named
    if len(distinct) == 1:
        segs = _same_watch_segments(lines, ref_lines, watch_index)
        if segs:
            return "blocks", segs
    if not distinct and sum(1 for l in lines if _is_foreign_listing_line(l, watch_index)) >= 3:
        # a stock list of watches the catalogue knows none of ('Q9068671 fullset2023y HKD 41,700' x 50): one
        # row per line (not in database), never ONE row with the first line's price for the whole list
        return "list", [content]
    if len(distinct) <= 1 and not _each_ref_line_priced_below(lines, ref_lines):
        cut = _unknown_block_above_one_watch(lines, ref_lines)
        if cut:
            return "blocks", cut
        return "single", [own_listing_lines(content, watch_index)]
    if all(_line_has_price(lines[i]) for i in ref_lines):
        return "list", [content]

    blocks: list[list[str]] = []
    cur: list[str] = []
    carry: list[str] = []
    cur_ref = cur_price = False
    for i, line in enumerate(lines):
        is_ref = i in ref_lines
        is_price = _line_has_price(line)
        if not is_ref and not (cur_ref and not cur_price) and _is_unreferenced_full_listing(line, watch_index):
            # a complete listing of a watch the catalogue has no reference for ('F.P.Journe Octa Titanium
            # 12/2021 like new 1.1m hkd'): never the header of the next watch
            blocks.append([line])
            continue
        if is_ref:
            if cur_ref and not is_price and any(_line_has_price(l) for l in carry) \
                    and _each_ref_line_priced_below(lines, ref_lines) \
                    and any(_unknown_watch_name_line(l) for l in carry if not _line_has_price(l)):
                blocks += [cur, carry]          # the same, between two known watches
                cur, carry = [], []
                cur_price = False
            elif cur_ref:
                blocks.append(cur)
                cur, carry = carry, []
                cur_price = False
            elif cur_price and not is_price and _each_ref_line_priced_below(lines, ref_lines) \
                    and any(_unknown_watch_name_line(l) for l in cur if not _line_has_price(l)):
                # a whole block of a watch the catalogue does not know above the first known one ('3 999999 Green
                # Oys' / 'USED 2012' / 'HKD 61,100'): its own listing, never the head of the next watch (Dec 17:
                # the cut moved one block down, every watch got the year and price of the block above)
                blocks.append(cur + carry)
                cur, carry = [], []
                cur_price = False
            else:
                cur += carry
                carry = []
            cur.append(line)
            cur_ref = True
            cur_price = cur_price or is_price
        elif cur_ref and cur_price:
            carry.append(line)
        else:
            cur.append(line)
            cur_price = cur_price or is_price
    if cur or carry:
        blocks.append(cur + carry)
    return "blocks", ["\n".join(b) for b in blocks if b]


# --- Discarded messages (§2 tab 5) --------------------------------------------

_TRIVIAL_QUERY_RE = re.compile(
    r'^\W*(?:wtb|wts|\?+|price\s*\?*|pm|pm\s+me|pls\s+pm|dm|dm\s+me|how\s+much\s*\?*|hm\s*\?*|interested\s*\?*)\W*$',
    re.IGNORECASE,
)
_NON_WATCH_RE = re.compile(
    r'(?<![a-z])(?:spare\s+parts?|parts?\s+only|bags?|handbags?|birkin|kelly\s+\d{2}|jewel(?:le)?ry|necklace|'
    r'earrings?|bracelet\s+only|bangle|pendant|cufflinks?|sunglasses|clasp\s+only|links?\s+only|'
    r'crown\s+only|bezel\s+only|dial\s+only|movement\s+only|winder)(?![a-z])',
    re.IGNORECASE,
)
_THANKS_RE = re.compile(r'(?<![a-z])(?:thanks?|thank\s+you|thx|tks|ty|danke|merci|grazie|cheers)(?![a-z])', re.I)
_FEEDBACK_RE = re.compile(
    r'(?<![a-z])(?:received|legit|recommend(?:ed)?|great\s+deal|smooth\s+deal|good\s+deal|feedback|'
    r'trusted|reliable|arrived)(?![a-z])', re.I)
_QUESTION_RE = re.compile(r'\?\s*$|^(?:who|what|where|when|why|how|anyone|any1|does|do|is|are|can|could)\b', re.I)


def discard_reason_for_chat(content: str) -> str:
    text = _clean_text(content).strip()
    if _THANKS_RE.search(text):
        return "Thanks"
    if _FEEDBACK_RE.search(text):
        return "Feedback"
    if _QUESTION_RE.search(text):
        return "Question"
    return "Chat"


# --- Unknown currencies (§8.4) ------------------------------------------------

_SUPPORTED_ISO = {"USD", "USDT", "HKD", "EUR", "GBP", "CHF", "AED", "SGD", "CNY", "JPY", "RMB"}
_OTHER_ISO = ("THB|MYR|INR|KRW|TWD|AUD|CAD|NZD|RUB|TRY|SAR|QAR|KWD|BHD|OMR|IDR|PHP|VND|BRL|MXN|ZAR|SEK|"
              "NOK|DKK|PLN|CZK|HUF|ILS|EGP|NGN|BTC|ETH")
_UNKNOWN_CURRENCY_RE = re.compile(
    r'\d[\d,.]*\s?[kKmM]?\s*(' + _OTHER_ISO + r')(?![a-z])|(?<![a-z])(' + _OTHER_ISO + r')\s*:?\s*\d',
    re.IGNORECASE,
)


def unknown_currency(text: str) -> Optional[str]:
    """A currency the generator does not support ('350k THB'), else None."""
    m = _UNKNOWN_CURRENCY_RE.search(_normalize_price_text(text or ""))
    if not m:
        return None
    code = (m.group(1) or m.group(2) or "").upper()
    return code if code and code not in _SUPPORTED_ISO else None


# --- Row building --------------------------------------------------------------

def _candidate_meta(watches: list[dict], reason: str = "", score: Optional[float] = None) -> list[dict]:
    out = []
    for w in watches or []:
        if not w or not w.get("ws_code"):
            continue
        out.append({
            "ws_code": w.get("ws_code") or "",
            "brand": w.get("brand") or "",
            "model": w.get("model") or "",
            "reference": w.get("reference") or "",
            "score": score,
            "reason": reason,
        })
    return out


def shortlist_candidates(text: str, watch_index: dict, brand_hint: Optional[str] = None,
                         limit: int = 10) -> list[dict]:
    """5–10 plausible catalog watches for a text: same reference stem / digit
    sequence first, then alias hits, then the closest strings."""
    found: list[dict] = []

    def add(ws):
        for w in ws:
            if w and not any(w is f for f in found):
                found.append(w)

    refs = find_references(text, watch_index) or ([_extract_ref_from_line(text)] if _extract_ref_from_line(text) else [])
    for r in refs:
        rl = r.lower()
        add(watch_index["by_reference"].get(rl, []))
        add(watch_index["by_oem_ref"].get(rl, []))
        add((watch_index.get("by_stem") or {}).get(ref_stem(rl), []))
        add((watch_index.get("by_digits") or {}).get(digit_key(rl), []))
    pat = watch_index.get("_alias_pattern")
    if pat:
        for m in pat.finditer(text.lower()):
            add(watch_index["by_alias"].get(m.group(0), []))
    if len(found) < limit and refs and watch_index.get("fuzzy_by_digits"):
        # Closest strings among references that share the first digits — keeps
        # the scan small on a large catalog.
        for r in refs[:2]:
            dk = digit_key(r)
            if len(dk) < 3:
                continue
            prefix_index = watch_index.get("fuzzy_by_prefix3")
            if prefix_index is not None:
                choices = list(prefix_index.get(dk[:3], []))
            else:
                choices = [c for key, lst in watch_index["fuzzy_by_digits"].items() if key[:3] == dk[:3] for c in lst]
            if brand_hint:
                bh = brand_hint.lower()
                choices = [c for c in choices if (c[1].get("brand") or "").lower() == bh] or choices
            if not choices:
                continue
            for _s, _score, idx in process.extract(r.lower(), [c[0] for c in choices], scorer=fuzz.WRatio, limit=15):
                if _score >= 70:
                    add([choices[idx][1]])
    if brand_hint:
        bh = brand_hint.lower()
        found.sort(key=lambda w: (w.get("brand") or "").lower() != bh)
    return found[:limit]


def _read_line_date(text: str, ref_month: int = 12, ref_year: int = 2099) -> DateRead:
    text = _normalize_hyphens(text or "")

    def blank(m):
        g, after = m.group(0), text[m.end():]
        # "4400000 hkd 2022" / "$1,100,000hkd 2024": the amount came first, so the number behind the currency
        # is the year, not a price (parser audit, Nov 2026)
        # "31000$ 2025": the same with the dollar sign glued behind the amount
        cy = re.fullmatch(r"((?:[a-z]{3,4}|hk\$|us\$|[$€£¥])[ \t]*:?[ \t]*)((?:19|20)\d\d)", g, re.I)
        if cy and re.search(r"\d[\d,.]*[ \t]?[kKmM]?[ \t]*$", text[:m.start()]) and not after[:1].isdigit():
            return " " * len(cy.group(1)) + cy.group(2)
        # "complete set in 2018..10200USD", "not used in 2005,.31200USD": a year, a run of dots/commas, then the
        # price; the amount pattern must not swallow the year into the price
        yd = re.match(r"((?:19[6-9]|20[0-2])\d)[.,]{2,}(?=\d)", g)
        if yd:
            return yd.group(1) + " " * (len(g) - 4)
        # "€108,750 126506A 2025 usdt payment": a year in front of a bare currency label, with a price already
        # written earlier in the line (the label is the payment currency, the number is no amount)
        yl = re.fullmatch(r"((?:19[6-9]|20[0-2])\d)[ \t]*(?:usdt|usd|hkd|eur|euro|gbp|chf|aed|sgd|cny|rmb|jpy)", g, re.I)
        # "5212A white 2023 USDT full set HKD 301K": the same with the price written later in the line
        if yl and not re.match(r"[ \t]*[:=]?[ \t]*(?:hk\$|us\$|[$€£¥])?[ \t]*\d", after) and (
                re.search(r"[$€£¥][ \t]?\d", text[:m.start()]) or _CUR_THEN_AMOUNT_RE.search(after)
                or re.search(r"\d[\d,.]*[ \t]?[kKmM]?[ \t]*(?:hk\$|hkd|usdt?|eur|euros?|aed|rmb|cny|chf|gbp|€|£|\$)(?![a-z])", after, re.I)):
            return yl.group(1) + " " * (len(g) - 4)
        # "hkd 11/2026": the price pattern must not eat the month of a date behind the price
        if re.search(r"(?<![\d.,])(?:\d{1,2}|20[0-2]\d)$", g) and re.match(r"[/.\-]\d", after):
            return g
        # "hkd 2024new": a year glued to a word; "2022 HKD $1,930,000": a year, then the price
        if re.search(r"(?<![\d.,])20[0-2]\d$", g) and re.match(r"[a-z]", after, re.I):
            return g
        # "2026 usd=$$510K": the label declares the currency of the amount behind it
        if re.fullmatch(r"20[0-2]\d[ \t]*[a-z]{3,4}", g, re.I) and re.match(r"[ \t]*[:=]?[ \t]*[$€£]*[ \t]*\d", after):
            return g
        # "Black Leather 2020, HKD Good Condition 263000": a year, then a currency label without an amount
        yc = re.fullmatch(r"((?:19[6-9]|20[0-2])\d),[ \t]*[a-z]{3,4}", g, re.I)
        if yc and not re.match(r"[ \t]*[$€£]?[ \t]*\d", after):
            return yc.group(1) + " " * (len(g) - 4)
        # "$$483,000,2022y": the year glued to the price by a comma (a 4-digit group is no thousands group)
        gy = re.search(r"(?<=\d{3})[,.]((?:19[6-9]|20[0-2])\d)$", g)
        if gy and not after[:1].isdigit():
            return " " * (gy.start() + 1) + gy.group(1)
        # "$121000 W10": the W is a wood-card month, not ten thousand
        if re.search(r"[ \t]?[wW]$", g) and after[:1].isdigit():
            return " " * len(re.sub(r"[ \t]?[wW]$", "", g)) + g[len(re.sub(r"[ \t]?[wW]$", "", g)):]
        return " " * (m.end() - m.start())

    return read_date(_PRICE_SPAN_RE.sub(blank, text), ref_month, ref_year)


def _resolve_month_year(content: str, mode: str, ref_month: int, ref_year: int) -> tuple[Optional[str], str]:
    """Resolve month/year for a listing. Returns (raw_month_year, normalized).

    A written year always wins; an N-month / W-month only gives the month (and the year when none
    is written). Never fabricates a warranty date from the message timestamp. Future dates are
    rejected.
    """
    d = _read_line_date(content, ref_month, ref_year)
    suffix = "+" if mode == "WTB" else ""
    out = format_month_year(d, ref_month, ref_year, suffix)
    return (out or None), out


def _ctx_base_row(ctx: dict, watch: Optional[dict], brand: str = "") -> dict:
    return {
        "Nachrichten Art": ctx["mode"],
        "Marke": (watch or {}).get("brand") or brand or "",
        "WS-Code": (watch or {}).get("ws_code") or "",
        "Monat/Jahr": "",
        "Standort": "",
        "Zustand": "",
        "Bemerkungen": "",
        "Preis": "",
        "Nummer": ctx["phone"] or ctx["sender"],
        "Gruppe": ctx["group_name"],
        "Nachricht gepostet am": format_timestamp(ctx["timestamp"]),
    }


_WTB_CONDITION_LABEL = {"only_unworn": "Only Unworn", "used": "Can be Used", "any": "Can be Used"}
_FULL_SET_RE = re.compile(r"full\s*set|box\s*(?:&|and|\+)\s*papers?", re.I)
_WATCH_ONLY_RE = re.compile(r"watch\s*only|naked", re.I)


def _apply_wtb_fields(row: dict, wtb: dict) -> None:
    """Buy-request fields from ws_quality.wtb.parse_wtb_line:
    condition   only_unworn -> "Only Unworn", used / any -> "Can be Used", None -> "" (not stated, no status)
    firm_order  "sold order" / "confirm order" / "strong call" -> CSV column "Sold Order" = "Yes"
    year        "2022-2024" range or, when the text gave none, "2022+" / "10/26+" (year_from, year_to, month_from)
    full set / watch only are added to the remarks."""
    row["Zustand"] = _WTB_CONDITION_LABEL.get(wtb.get("condition") or "", "")
    row["Sold Order"] = "Yes" if wtb.get("firm_order") else ""
    y1, y2, m1 = wtb.get("year_from"), wtb.get("year_to"), wtb.get("month_from")
    if y1 and y2 and y2 != y1:
        row["Monat/Jahr"] = f"{y1}-{y2}"
    elif y1 and not row.get("Monat/Jahr"):
        row["Monat/Jahr"] = f"{m1:02d}/{y1 % 100:02d}+" if m1 else f"{y1}+"
    extra = []
    if wtb.get("full_set_required") and not _FULL_SET_RE.search(row.get("Bemerkungen") or ""):
        extra.append("Fullset")
    if wtb.get("watch_only_ok"):
        # "naked ok" / "watch only ok": the request remark replaces the offer remark "only watch"
        parts = [p.strip() for p in re.split(r"[;,]", row.get("Bemerkungen") or "") if p.strip()]
        kept = [p for p in parts if p.lower() != "only watch"]
        if len(kept) != len(parts):
            row["Bemerkungen"] = ", ".join(kept)
        if not _WATCH_ONLY_RE.search(row.get("Bemerkungen") or ""):
            extra.append("Watch only OK")
    if extra:
        row["Bemerkungen"] = "; ".join([p for p in (row.get("Bemerkungen"), *extra) if p])


def _join_remarks(*parts: str) -> str:
    """Remark segments joined with '; ', every remark once ('Ready Stock; Ready Stock' -> 'Ready Stock')."""
    seen: set[str] = set()
    segments: list[str] = []
    for part in parts:
        for seg in (part or "").split("; "):
            items = []
            for item in seg.split(", "):
                key = item.strip().lower()
                if key and key not in seen:
                    seen.add(key)
                    items.append(item.strip())
            if items:
                segments.append(", ".join(items))
    return "; ".join(segments)


def _listing_header_condition(scope: str, mode: str, ctx: dict) -> tuple[Optional[str], str]:
    """(condition of the header directly above the watch, the watch lines) of a multi-line listing.
    A header is a line without watch and price that names a condition ("Sell new", "Like New
    conditions"); it counts until the next header. The condition rules then read the watch lines
    only, so the header word never counts as a word "in the line"."""
    lines = [l for l in scope.split("\n") if l.strip()]
    watch_index = ctx.get("watch_index") or {}
    first = next((i for i, l in enumerate(lines)
                  if _line_has_price(l) or _extract_ref_from_line(l) or find_references(l, watch_index)), None)
    if not first:
        return None, scope
    cond = None
    for l in lines[:first]:
        c = _detect_section_condition(l, mode)
        if c:
            cond = c
        elif _is_section_header(l) or re.search(r"[A-Za-z0-9\u4e00-\u9fff]", _clean_text(l)):
            cond = None
    return cond, "\n".join(lines[first:])


def _ref_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _own_watch_line(scope: str, watch: Optional[dict]) -> Optional[str]:
    """The one line of a multi-line scope that names the matched watch (its reference or WS code), else None."""
    if not watch:
        return None
    keys = set()
    for field in ("ws_code", "reference"):
        first = (watch.get(field) or "").split()
        if first:
            keys.add(_ref_key(first[0]))
            keys.add(_ref_key(re.split(r"[.\-]", first[0])[0]))
    keys = {k for k in keys if len(k) >= 4 and re.search(r"\d", k)}
    if not keys:
        return None
    hits = [ln for ln in scope.split("\n") if ln.strip() and any(k in _ref_key(ln) for k in keys)]
    return hits[0] if len(hits) == 1 else None


_YEARISH_RE = re.compile(r"(?<![\d])(?:19|20)\d{2}(?![\d])|(?<![\d])\d{2}[ \t]?y(?:rs?|ears?)?(?![a-z])|"
                         r"(?<![\d/.])\d{1,2}[/.\-]\d{2,4}(?![\d])|(?<![a-z])[nw][ \t]?\d{1,2}(?![\d])", re.I)


def _own_line_wins(row: dict, scope: str, ctx: dict, watch: Optional[dict]) -> None:
    """A year or condition written on the watch's own line beats one from the lines around it.

    "2018y / 26331st blue $310,000, 2023y" is 2023, and "<other watch> - New (Open) - $520,000 / RM011 RG -
    Mint 04/2016 - $150,000" is the RM011 in mint (used) condition: the "New" belongs to the watch above."""
    own = _own_watch_line(scope, watch)
    if not own or own.strip() == scope.strip():
        return
    mode = ctx["mode"]
    _raw, own_my = _resolve_month_year(own, mode, ctx["ref_month"], ctx["ref_year"])
    if own_my and re.search(r"\d{4}|/\d{2}", own_my):
        row["Monat/Jahr"] = own_my
    # only a condition the line WRITES ("Mint", "used", "new"): one inferred from an old year must not beat a
    # header ("ROLEX NEW / 116505 Black 2023 $410k" stays new)
    worded = _YEARISH_RE.sub(" ", own)
    own_cond = extract_condition_from_line(worded, None, mode, ctx["ref_year"])
    if own_cond and not _same_watch_condition_line(scope, own, ctx.get("sender_country")):
        row["Zustand"] = own_cond


def _same_watch_condition_line(scope: str, own: str, sender_country: Optional[str]) -> bool:
    """Another line of the scope states a condition and belongs to the SAME watch (no price, no reference of its
    own): "<ref> (New) / Price ... / Condition: Like New" - the dealer's condition line, which the own line must not
    overrule. A line with its own price or reference is another watch and does not count."""
    for ln in scope.split("\n"):
        if ln is own or not ln.strip() or ln.strip() == own.strip():
            continue
        if not _wts_word_condition(ln):
            continue
        if _extract_price_from_line_basic(ln, sender_country)[0] or _reference_tokens(ln):
            continue
        return True
    return False


def _own_price_scope(scope: str, watch: Optional[dict], sender_country: Optional[str]) -> str:
    """The text the price is read from. When the watch's own line has a price and a line ABOVE it has one too,
    the line above is another watch ("<other watch> - New - $520,000 / RM011 - Mint 04/2016 - $150,000"):
    read from the own line on. Otherwise the whole scope, as before."""
    if "\n" not in scope:
        return scope
    own = _own_watch_line(scope, watch)
    if not own:
        return scope
    lines = scope.split("\n")
    idx = lines.index(own)
    if not idx or not _extract_price_from_line_basic(own, sender_country)[0]:
        return scope
    if not any(_extract_price_from_line_basic(ln, sender_country)[0] for ln in lines[:idx]):
        return scope
    return "\n".join(lines[idx:])


def _fill_fields(row: dict, scope: str, ctx: dict, watch: Optional[dict], *, line_level: bool,
                 section_condition: Optional[str] = None, location_text: Optional[str] = None,
                 extra_remarks: str = "") -> list[str]:
    """Fill date, location, condition, remarks and price. Returns review reasons
    raised by the price (§7 rule 3, unknown currency, brand minimum)."""
    mode = ctx["mode"]
    reasons: list[str] = []
    _raw, month_year = _resolve_month_year(scope, mode, ctx["ref_month"], ctx["ref_year"])
    row["Monat/Jahr"] = month_year
    row["Standort"] = (extract_location(location_text or scope, ctx["sender_country"], mode)
                       if not line_level else (ctx["sender_country"] or "")) or ""
    if line_level:
        row["Zustand"] = extract_condition_from_line(scope, section_condition, mode, ctx["ref_year"]) or ""
    elif mode == "WTS" and "\n" in scope:
        header_cond, body = _listing_header_condition(scope, mode, ctx)
        body = drop_empty_condition_headings(body)
        row["Zustand"] = wts_condition(body, header_cond, ctx["ref_year"]) or ""
    else:
        row["Zustand"] = extract_condition(scope, mode, ref_year=ctx["ref_year"]) or ""
    if not line_level and "\n" in scope:
        _own_line_wins(row, scope, ctx, watch)

    remarks = normalize_remarks(scope, mode)
    loc = extract_location_remarks(location_text or scope, mode)
    row["Bemerkungen"] = _join_remarks(remarks, loc, extra_remarks)

    if mode == "WTB":
        # A buy request has a price only when the dealer states a target; no fallback to a bare number
        # (that is how "Looking for 126518 black" became HKD 126,518).
        wtb = parse_wtb_line(_normalize_price_text(scope), ctx.get("content") or "", ctx["sender_country"],
                             reference=(watch or {}).get("reference"),
                             current_year=ctx["ref_year"], current_month=ctx["ref_month"])
        price, currency = _fmt_amount(wtb["price"]), (wtb["currency"] if wtb["price"] else None)
        rule_reason = None
        _apply_wtb_fields(row, wtb)
    else:
        price_scope = scope if line_level else _own_price_scope(scope, watch, ctx["sender_country"])
        info = price_info(price_scope, ctx["sender_country"], line_level=line_level)
        price, currency, rule_reason = apply_list_price_rule(info, watch, ctx.get("rates"))
    if rule_reason:
        reasons.append(rule_reason)

    unknown = unknown_currency(scope)
    row["_currency_unknown"] = bool(unknown)
    if unknown:
        reasons.append(f"Unknown currency {unknown}")
    if mode == "WTS" and not price and not unknown and not rule_reason:
        lone = lone_discount(scope)
        reasons.append(f"Discount -{lone:g}% without a price" if lone else "No price found for WTS post")
    if price and watch:
        ok, why = validate_price(price, watch.get("brand"))
        if not ok:
            reasons.append(why)
    row["Preis"] = f"{price} {currency}" if price and currency else (price or "")
    return reasons


def _finish_row(row: dict, ctx: dict, scope: str, *, reason: str = "", candidates=None,
                extracted_ref: Optional[str] = None, discard_reason: Optional[str] = None) -> dict:
    row["Original Text"] = scope.strip()[:500]
    if reason:
        row["Review Reason"] = reason
        row["_review_reason"] = reason
    if extracted_ref:
        row["Extracted Ref"] = extracted_ref
    row["_original_content"] = scope.strip()
    row["_message_text"] = ctx.get("message") or ctx["content"]
    row["_attachments"] = list(ctx.get("attachments") or [])
    row["_msg_index"] = ctx["msg_index"]
    row["_sender_phone"] = ctx["phone"]
    row["_timestamp"] = ctx["timestamp"].isoformat() if isinstance(ctx["timestamp"], datetime) else str(ctx["timestamp"])
    row["_group"] = ctx["group_name"]
    row["_candidates"] = list(candidates or [])
    row["_discard_reason"] = discard_reason
    row.setdefault("_currency_unknown", False)
    return row


def _discard_row(ctx: dict, text: str, reason: str) -> dict:
    row = _ctx_base_row(ctx, None)
    return _finish_row(row, ctx, text, reason=reason, discard_reason=reason)


_WTB_PART_REQUEST_RE = re.compile(
    r"(?<![a-z])watch\s+straps?(?![a-z])|(?<![a-z])straps?\s+(?:for|only)(?![a-z])"
    r"|(?<![a-z])(?:\d+\s*)?(?:extra\s+)?links?\s+for(?![a-z])"
    r"|(?<![a-z])(?:buckle|deployant|deployment\s+clasp|folding\s+clasp)(?![a-z])"
    r"|(?<![a-z])(?:bracelet|band)\s+for(?![a-z])", re.I)
_OFFER_REQUEST_RE = re.compile(r"\b(?:offer|send)\s+(?:me|us)\b|\bwatches\s+(?:under|below|up\s+to)\s+\d", re.I)


def _route_listing(
    buckets: dict, ctx: dict, scope: str, matches: list[dict], diag: dict, *,
    line_level: bool, extracted_ref: Optional[str], brand_hint: Optional[str],
    section_condition: Optional[str] = None, fuzzy_score: Optional[int] = None,
    location_text: Optional[str] = None, extra_remarks: str = "", force_review: str = "",
) -> None:
    """Put one listing into its bucket: matched, needs_review, not_in_database,
    aftermarket or discarded. ``force_review``: a reason that always sends it to review."""
    mode = ctx["mode"]
    watch_index = ctx["watch_index"]
    review: list[str] = [force_review] if force_review else []
    if mode == "WTB" and _WTB_PART_REQUEST_RE.search(scope):
        # "WTB 2 links for 5130/1R", "WTB Watch Strap ... for Patek 5205R": a buyer of a part, not of the watch
        buckets["discarded"].append(_discard_row(ctx, scope, "Request for a part (strap, links, buckle)"))
        return
    if not ctx["phone"]:
        review.append("No phone number (contact name used)")

    # Aftermarket is never imported — even if only one part is aftermarket.
    am = remark_rules.is_aftermarket(scope, _ACTIVE_REMARK_CONFIG)
    if am:
        watch = matches[0] if len(matches) == 1 and not diag.get("unsure") else None
        row = _ctx_base_row(ctx, watch, brand_hint or "")
        _fill_fields(row, scope, ctx, watch, line_level=line_level, section_condition=section_condition,
                     location_text=location_text, extra_remarks=extra_remarks)
        buckets["aftermarket"].append(_finish_row(
            row, ctx, scope, reason=f"Aftermarket ({am})", extracted_ref=extracted_ref,
            candidates=_candidate_meta(matches[:3], "text match")))
        return

    if not matches:
        if mode == "WTB" and not extracted_ref:
            buckets["discarded"].append(_discard_row(ctx, scope, "WTB without reference or model"))
            return
        if _NON_WATCH_RE.search(scope):
            buckets["discarded"].append(_discard_row(ctx, scope, "Spare part, bag or jewellery"))
            return
        if not extracted_ref and _OFFER_REQUEST_RE.search(scope):
            # 'Please offer me only watches under 11k': a request for offers, not a watch with a price
            buckets["discarded"].append(_discard_row(ctx, scope, "Request for offers (no watch named)"))
            return
        row = _ctx_base_row(ctx, None, brand_hint or "")
        _fill_fields(row, scope, ctx, None, line_level=line_level, section_condition=section_condition,
                     location_text=location_text, extra_remarks=extra_remarks)
        reason = "No matching watch found in database"
        if not ctx["phone"]:
            reason += "; no phone number (contact name used)"
        cands = _candidate_meta(shortlist_candidates(scope, watch_index, brand_hint, limit=3), "similar text")
        buckets["not_in_database"].append(_finish_row(
            row, ctx, scope, reason=reason, extracted_ref=extracted_ref, candidates=cands))
        return

    unsure = len(matches) > 1 or bool(diag.get("unsure"))
    watch = None if unsure else matches[0]
    if unsure:
        review.append(diag.get("reason") or "Ambiguous match: " + ", ".join(
            w["ws_code"] for w in matches if w.get("ws_code")))
        # Keep the classic marker the image pass and AI verify read.
        if "Ambiguous match:" not in review[-1]:
            review.append("Ambiguous match: " + ", ".join(w["ws_code"] for w in matches if w.get("ws_code")))
    if fuzzy_score is not None and fuzzy_score < FUZZY_CONFIDENT_THRESHOLD:
        review.append(
            f"Similar reference — please verify ({fuzzy_score}% match: "
            + ", ".join(w["ws_code"] for w in matches if w.get("ws_code")) + ")")

    brand = matches[0].get("brand") if len({(w.get("brand") or "") for w in matches}) == 1 else (brand_hint or "")
    row = _ctx_base_row(ctx, watch, brand or "")
    if watch is None and fuzzy_score is not None and len(matches) == 1:
        row["WS-Code"] = matches[0]["ws_code"]
        row["Marke"] = matches[0]["brand"]
    review += _fill_fields(row, scope, ctx, watch or (matches[0] if len(matches) == 1 else None),
                           line_level=line_level, section_condition=section_condition,
                           location_text=location_text, extra_remarks=extra_remarks)

    cands = _candidate_meta(matches[:4], diag.get("reason") or "text match",
                            score=float(fuzzy_score) if fuzzy_score is not None else None)
    if review:
        if len(cands) < 2:
            extra = [w for w in shortlist_candidates(scope, watch_index, brand_hint, limit=4)
                     if w.get("ws_code") not in {c["ws_code"] for c in cands}]
            cands += _candidate_meta(extra[: 3 - len(cands)], "similar reference")
        buckets["needs_review"].append(_finish_row(
            row, ctx, scope, reason="; ".join(review), extracted_ref=extracted_ref, candidates=cands[:4]))
    else:
        buckets["matched"].append(_finish_row(row, ctx, scope, extracted_ref=extracted_ref, candidates=cands[:1]))


def _match_listing_text(text: str, watch_index: dict, brand_hint: Optional[str]) -> tuple[list[dict], dict, Optional[int], Optional[str]]:
    """Match a single listing text (whole message or block).
    Returns (matches, diag, fuzzy_score, extracted_ref)."""
    diag: dict = {}
    refs = find_references(text, watch_index)
    extracted = refs[0] if refs else _extract_ref_from_line(text.split('\n')[0]) if text else None
    matches = match_watch(text, watch_index, brand_hint=brand_hint, diag=diag)
    fuzzy_score = None
    if not matches and refs:
        line = next((l for l in text.split('\n') if refs[0].lower() in _normalize_hyphens(l).lower()), text)
        cleaned = _normalize_hyphens(_clean_text(line))
        pos = cleaned.lower().find(refs[0].lower())
        tokens = (cleaned[pos + len(refs[0]):] if pos >= 0 else cleaned).split()
        # Descriptor words on other lines of the block count too.
        tokens += [t for l in text.split('\n') if l is not line for t in _clean_text(l).split()]
        diag = {}
        matches, fuzzy_score = match_watch_by_ref(refs[0], watch_index, brand_hint=brand_hint,
                                                  line_tokens=tokens, return_fuzzy_score=True, diag=diag)
        if fuzzy_score is None:
            matches = _resolve_gem_pair(text, matches, diag)
    return matches, diag, fuzzy_score, extracted


def parse_stock_list(
    content: str,
    mode: str,
    watch_index: dict,
    sender: str,
    timestamp: datetime,
    group_name: str,
    ref_month: int,
    ref_year: int,
    phone: Optional[str],
    sender_country: Optional[str],
    ctx: Optional[dict] = None,
    buckets: Optional[dict] = None,
) -> tuple[list[dict], list[dict], list[dict]]:
    """Parse a line-by-line stock list (one watch per line, price on the same line).
    Returns (matched_rows, needs_review_rows, not_in_database_rows); aftermarket and
    discarded rows go into `buckets` when given.

    A brand header ('Patek Used ✨✨') sets the brand for the following lines; a
    line that starts with a brand and a reference ('AP 15407ST …') is a watch line
    whose brand applies to that line only.
    """
    if ctx is None:
        ctx = {"mode": mode, "watch_index": watch_index, "sender": sender, "timestamp": timestamp,
               "group_name": group_name, "ref_month": ref_month, "ref_year": ref_year, "phone": phone,
               "sender_country": sender_country, "attachments": [], "msg_index": -1, "content": content,
               "rates": None}
    own_buckets = buckets is None
    if buckets is None:
        buckets = _new_buckets()
    start_counts = {k: len(v) for k, v in buckets.items()}

    current_brand = None
    section_condition = None
    msg_location_remarks = extract_location_remarks(content, mode) or ""

    # Merge split lines: reference on one line, price/year on the next 1-3 lines.
    raw_lines = content.split('\n')
    lines = []
    i = 0
    while i < len(raw_lines):
        stripped_cur = raw_lines[i].strip()
        if stripped_cur:
            ref_cur = _extract_ref_from_line(stripped_cur)
            price_cur, _ = extract_price_from_line(stripped_cur, sender_country) if ref_cur else (None, None)
            if ref_cur and not price_cur:
                merged = stripped_cur
                consumed = 0
                for look in range(1, 4):
                    if i + look >= len(raw_lines):
                        break
                    nxt = raw_lines[i + look].strip()
                    if not nxt:
                        continue
                    if _extract_ref_from_line(nxt) or detect_brand_header(nxt):
                        break
                    price_nxt, _ = extract_price_from_line(nxt, sender_country)
                    if price_nxt and _has_reflike_token(nxt):
                        break           # another watch's line (reference not in the catalogue): keeps its own price

                    year_nxt = extract_year_from_line(nxt) or extract_month_year_from_text(nxt)
                    merged += " " + nxt
                    consumed = look
                    if price_nxt:
                        break
                    if not year_nxt and not re.search(r'\b(?:used|new|unworn|nos|bnib|full\s*set|brand\s*new)\b', nxt, re.IGNORECASE):
                        break
                if consumed > 0:
                    lines.append(merged)
                    i += consumed + 1
                    continue
        lines.append(raw_lines[i])
        i += 1

    # Closing line(s) of the list ("all full set, usdt accepted"): no watch, no price, at the
    # end - their remarks and condition apply to every watch line above (test chats Nov 2026).
    footer: list[str] = []
    for tail in reversed([l.strip() for l in lines if l.strip()]):
        if (_extract_ref_from_line(tail) or _line_has_price(tail) or detect_brand_header(tail) is not None
                or len(footer) >= 2):
            break
        footer.insert(0, tail)
    footer_text = "\n".join(footer)
    footer_remarks = normalize_remarks(footer_text, mode) if footer_text else ""
    footer_condition = _detect_section_condition(footer_text, mode) if footer_text else None
    if footer_remarks:
        msg_location_remarks = "; ".join(x for x in (msg_location_remarks, footer_remarks) if x)
    if footer_condition and section_condition is None:
        section_condition = footer_condition

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped in footer:
            continue

        brand = detect_brand_header(stripped)
        if brand is not None:
            current_brand = brand
            section_condition = _detect_section_condition(stripped, mode)
            continue
        if _is_section_header(stripped) or _is_condition_header(stripped, mode, watch_index):
            cond = _detect_section_condition(stripped, mode)
            if cond:
                section_condition = cond
            elif re.search(r"[A-Za-z0-9\u4e00-\u9fff]", _clean_text(stripped)):
                # Another header (not just decoration) ends the one above it
                section_condition = None
            continue

        ref = _extract_ref_from_line(stripped)
        if re.search(r'\bsold\b', stripped, re.IGNORECASE):
            continue

        line_brand = detect_brand_from_content(stripped) or current_brand
        if not ref:
            # A nickname / alias line with a price still is a listing ("Pepsi jub N3 150k").
            if not _line_has_price(stripped):
                continue
            diag: dict = {}
            alias_hits = match_watch(stripped, watch_index, brand_hint=line_brand, diag=diag)
            if not alias_hits:
                continue
            _route_listing(buckets, ctx, stripped, alias_hits, diag, line_level=True, extracted_ref=None,
                           brand_hint=line_brand, section_condition=section_condition,
                           location_text=content, extra_remarks="")
            continue

        cleaned_line = _normalize_hyphens(_clean_text(stripped)).strip()
        ref_pos = cleaned_line.lower().find(ref.lower())
        remaining = cleaned_line[ref_pos + len(ref):].strip() if ref_pos >= 0 else cleaned_line[len(ref):].strip()
        line_tokens = remaining.split() if remaining else []

        diag = {}
        watch_matches, fuzzy_score = match_watch_by_ref(
            ref, watch_index, brand_hint=line_brand,
            line_tokens=line_tokens, return_fuzzy_score=True, diag=diag,
        )
        if fuzzy_score is None:
            watch_matches = _resolve_gem_pair(stripped, watch_matches, diag)
        if not watch_matches:
            diag = {}
            watch_matches = match_watch(stripped, watch_index, brand_hint=line_brand, diag=diag)

        _route_listing(buckets, ctx, stripped, watch_matches, diag, line_level=True, extracted_ref=ref,
                       brand_hint=line_brand, section_condition=section_condition, fuzzy_score=fuzzy_score,
                       location_text=None,
                       extra_remarks=msg_location_remarks)

    if own_buckets:
        return buckets["matched"], buckets["needs_review"], buckets["not_in_database"]
    return (buckets["matched"][start_counts["matched"]:],
            buckets["needs_review"][start_counts["needs_review"]:],
            buckets["not_in_database"][start_counts["not_in_database"]:])


def _find_watch_line(content: str, watch: Optional[dict]) -> str:
    """Return the single line of `content` most likely to describe the matched watch.
    Falls back to the full content when no anchor is found."""
    if not watch or not content:
        return content
    anchors = []
    for key in ("ws_code", "reference"):
        val = watch.get(key) if isinstance(watch, dict) else None
        if val:
            anchors.append(str(val).lower())
    aliases = watch.get("aliases") if isinstance(watch, dict) else None
    if isinstance(aliases, (list, tuple)):
        anchors.extend(str(a).lower() for a in aliases if a)
    oem_refs = watch.get("oem_references") if isinstance(watch, dict) else None
    if isinstance(oem_refs, (list, tuple)):
        anchors.extend(str(o).lower() for o in oem_refs if o)

    if not anchors:
        return content

    lines = content.splitlines()
    if len(lines) <= 1:
        return content

    for line in lines:
        low = line.lower()
        for a in anchors:
            if a and a in low:
                return line.strip()
    return content


def _build_row(
    mode: str,
    content: str,
    sender: str,
    timestamp: datetime,
    group_name: str,
    ref_month: int,
    ref_year: int,
    sender_country: Optional[str],
    phone: Optional[str] = None,
    watch: Optional[dict] = None,
    reason: str = "",
    attachments: Optional[list[str]] = None,
) -> dict:
    """Build a CSV row dict for one listing text (kept for callers outside the main loop)."""
    ctx = {"mode": mode, "watch_index": {}, "sender": sender, "timestamp": timestamp,
           "group_name": group_name, "ref_month": ref_month, "ref_year": ref_year, "phone": phone,
           "sender_country": sender_country, "attachments": attachments or [], "msg_index": -1,
           "content": content, "rates": None}
    row = _ctx_base_row(ctx, watch)
    _fill_fields(row, content, ctx, watch, line_level=False)
    _finish_row(row, ctx, _find_watch_line(content, watch), reason=reason)
    row["Review Reason"] = reason
    row["_review_reason"] = reason
    row["_original_content"] = content
    return row


_DOTTED_REF_RE = re.compile(r"(?<![\w.])\d{2,4}(?:\.\d{1,4}){3,}[A-Za-z]{0,3}(?![\w])")


def _price_values_in_text(text: str) -> set[int]:
    """Every price the text actually states (currency-tagged, k/m, or a bare
    4+ digit number that is not part of a reference)."""
    t = _normalize_price_text(text or "")
    values: set[int] = set()
    for p, _c in extract_all_prices(t):
        v = _num(p)
        if v:
            values.add(int(round(v)))
    for fn in (extract_price, _extract_price_from_line_basic):
        for line in [t] + t.split("\n"):
            p, _c = fn(line)
            v = _num(p)
            if v:
                values.add(int(round(v)))
    info = price_info(t)
    for key in ("price", "base_price"):
        v = _num(info.get(key))
        if v:
            values.add(int(round(v)))
    masked_refs = t
    for line in t.split("\n"):
        r = _extract_ref_from_line(line)
        if r:
            masked_refs = masked_refs.replace(r, " ")
    # Dotted brand references ('324.23.38.50.02.002') are not prices: their '02.002' tail read as 2,002 let an
    # AI verdict "confirm" a price that was only a reference's digits.
    for r in sorted(set(_reference_tokens(t)), key=len, reverse=True):
        masked_refs = masked_refs.replace(r, " ")
    masked_refs = _DOTTED_REF_RE.sub(" ", masked_refs)
    for m in re.finditer(r'(?<![\w/\-.])(\d[\d,.]*(?:\s?[kKmM](?![a-z]))?)(?![\w/\-])', masked_refs):
        raw = m.group(1)
        if len(re.sub(r'\D', '', raw)) < 4 and not re.search(r'[kKmM]$', raw):
            continue
        v = _num(_format_price(raw))
        if v:
            values.add(int(round(v)))
    return values


def price_in_text(price: str, text: str) -> bool:
    """True when `price` (e.g. '177,000') is one of the prices written in `text`."""
    v = _num(_format_price(str(price)) or str(price))
    if not v:
        return False
    return int(round(v)) in _price_values_in_text(text)


def _is_discount_base(price: str, text: str, row_price: Optional[str]) -> bool:
    """`price` is the number a discount in `text` is taken from, and the row holds the discounted result."""
    d = find_discount(_normalize_price_text(text or ""))
    current = _num((row_price or "").split(" ")[0])
    v = _num(_format_price(price) or price)
    return bool(d and v and current and round(v) == round(d.base) and abs(current - d.price) <= 1)


def _rows_to_csv(rows: list[dict]) -> str:
    """Convert list of row dicts to CSV string (internal '_' fields are skipped)."""
    if not rows:
        return ""
    output = io.StringIO()
    all_keys = list(CSV_HEADERS)
    for row in rows:
        for key in row:
            if key not in all_keys and not key.startswith("_"):
                all_keys.append(key)
    writer = csv.DictWriter(output, fieldnames=all_keys, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return output.getvalue()


def canonical_month_year(my: str) -> str:
    """'10/26' = 'N10/2026' = 'W10/26' = '10/2026' → '10/26' (for duplicate checks)."""
    t = (my or "").strip().lower()
    plus = t.endswith("+")
    t = t.rstrip("+").rstrip("y")
    m = re.match(r'^[nw]?(\d{1,2})[/\-.](\d{2}|\d{4})$', t)
    if m:
        out = f"{int(m.group(1)):02d}/{int(m.group(2)) % 100:02d}"
        return out + ("+" if plus else "")
    return (my or "").strip().lower()


def _make_dedup_key(ws_code: str, phone: str, price: str, currency: str, month_year: str) -> str:
    """Generate a dedup key from order fields.
    Key: ws_code|phone|price_numeric|currency|month_year (all normalized; dates
    are normalised first so 10/26, N10/2026 and W10 are one listing)."""
    ws = ws_code.strip().lower() if ws_code else ""
    ph = re.sub(r'[\s\-\(\)]', '', phone).strip() if phone else ""
    pr = re.sub(r'[^\d]', '', price.split()[0]) if price else ""
    cur = currency.strip().upper() if currency else ""
    my = canonical_month_year(month_year)
    return f"{ws}|{ph}|{pr}|{cur}|{my}"


BUCKETS = ("matched", "matched_via_image", "needs_review", "not_in_database", "discarded", "aftermarket")


def _new_buckets() -> dict[str, list[dict]]:
    return {k: [] for k in BUCKETS}


# Photos are attached to a text only when it is clear (§5): same sender, at most
# two minutes apart, nothing in between, and the text holds exactly one watch.
PHOTO_ATTACH_WINDOW_SECONDS = 120


def attach_photos(messages: list[dict]) -> list[dict]:
    """Move photo-only messages onto the neighbouring caption of the same sender.

    A photo-only message is attached to the next message (or, failing that, the
    previous one) only when it comes from the same sender within two minutes with
    nothing in between. Photo-only messages that were attached are flagged with
    `_photo_attached` so the main loop skips them.
    """
    def _is_photo_only(m):
        return bool(m.get("attachments")) and not _strip_media_markers(m.get("content") or "").strip()

    def _close(a, b):
        try:
            return abs((a["timestamp"] - b["timestamp"]).total_seconds()) <= PHOTO_ATTACH_WINDOW_SECONDS
        except Exception:
            return False

    for i, msg in enumerate(messages):
        if not _is_photo_only(msg) or msg.get("_photo_attached"):
            continue
        for j in (i + 1, i - 1):
            if not 0 <= j < len(messages):
                continue
            other = messages[j]
            if other.get("sender") != msg.get("sender") or not _close(msg, other):
                continue
            if _is_photo_only(other) or not (other.get("content") or "").strip():
                continue
            if other.get("attachments") and j == i - 1:
                continue  # previous text already has its own photo
            other["attachments"] = list(other.get("attachments") or []) + [
                a for a in msg["attachments"] if a not in (other.get("attachments") or [])]
            msg["_photo_attached"] = True
            break
    return messages


def _process_messages_sync(
    messages: list[dict],
    mode: str,
    watch_index: dict,
    group_name: str,
    ref_month: int,
    ref_year: int,
    progress_state: Optional[dict] = None,
    rates: Optional[dict] = None,
) -> dict:
    """CPU-bound main processing loop. Runs in a thread pool so it doesn't
    block the async event loop.

    Each message is split into listings (§3) and every listing lands in one
    bucket: matched, needs_review, not_in_database, aftermarket or discarded.
    """
    global _fuzzy_match_count

    buckets = _new_buckets()
    detected_posts = 0
    total_messages = len(messages)
    attach_photos(messages)

    for idx, msg in enumerate(messages):
        if progress_state is not None and total_messages > 0 and idx % 20 == 0:
            pct = 15 + int((idx / total_messages) * 60)
            progress_state["percent"] = pct
            progress_state["detail"] = f"Processing messages... {idx:,}/{total_messages:,}"
        if msg.get("_photo_attached"):
            continue
        content = _clean_message(_strip_media_markers(msg["content"]).strip())
        sender = msg["sender"]
        timestamp = msg["timestamp"]
        attachments = msg.get("attachments") or []
        phone = extract_phone_number(sender)
        sender_country = get_country_from_phone(phone) if phone else None
        ctx = {"mode": mode, "watch_index": watch_index, "sender": sender, "timestamp": timestamp,
               "group_name": group_name, "ref_month": ref_month, "ref_year": ref_year, "phone": phone,
               "sender_country": sender_country, "attachments": attachments, "msg_index": idx,
               "content": content, "message": content, "rates": rates}

        if not content:
            if attachments:
                buckets["discarded"].append(_discard_row(ctx, "", "Photo only"))
            continue
        if _SKIP_RE.search(content):
            continue
        if attachments and _TRIVIAL_QUERY_RE.match(_clean_text(content)):
            buckets["discarded"].append(_discard_row(ctx, content, "Photo with only WTB / ? / price? / pm"))
            continue

        # Post type per section: one message can yield WTS and WTB sections, each processed in its own
        # mode. Adverts (is_advert) and chatter produce no section.
        sections = message_sections(content)
        if not sections:
            if not should_skip_message(content):
                reason = "Advert / promotion" if is_advert(content) else discard_reason_for_chat(content)
                buckets["discarded"].append(_discard_row(ctx, content, reason))
            continue
        sections = [(m, t) for m, t in sections if m == mode]
        if not sections:
            continue
        detected_posts += 1
        # Untagged prices of this message: explicit "prices in HKD", majority currency, "HK stock", sender country
        _MESSAGE_CURRENCY.set(message_currency(content, sender_country, group_name))

        before = {k: len(v) for k, v in buckets.items()}
        for _mode, section in sections:
            section = drop_date_header_lines(section)
            sctx = {**ctx, "content": section}
            kind, texts = split_message_into_listings(section, watch_index)
            if kind == "list" or (kind == "single" and _is_stock_list_message(section)
                                  and len(find_references(section, watch_index)) > 1):
                parse_stock_list(content=section, mode=mode, watch_index=watch_index, sender=sender,
                                 timestamp=timestamp, group_name=group_name, ref_month=ref_month,
                                 ref_year=ref_year, phone=phone, sender_country=sender_country,
                                 ctx=sctx, buckets=buckets)
            else:
                force = (f"{len(texts)} references and a different number of prices: which price belongs "
                         f"to which watch is not clear") if kind == "review" else ""
                for text in texts:
                    brand_hint = detect_brand_from_content(text) or detect_brand_from_content(section)
                    matches, diag, fuzzy_score, extracted = _match_listing_text(text, watch_index, brand_hint)
                    _route_listing(buckets, sctx, text, matches, diag, line_level=False, extracted_ref=extracted,
                                   brand_hint=brand_hint, fuzzy_score=fuzzy_score,
                                   location_text=section if len(texts) == 1 else text, force_review=force)

        # A photo belongs to a listing only when the message holds exactly one watch.
        new_rows = [r for k in ("matched", "needs_review", "not_in_database", "aftermarket")
                    for r in buckets[k][before[k]:]]
        if len(new_rows) != 1:
            for r in new_rows:
                r["_attachments"] = []
        for r in new_rows:
            r["_listing_count"] = len(new_rows)

    _MESSAGE_CURRENCY.set(None)
    return {
        "matched_rows": buckets["matched"],
        "needs_review_rows": buckets["needs_review"],
        "not_in_database_rows": buckets["not_in_database"],
        "aftermarket_rows": buckets["aftermarket"],
        "discarded_rows": buckets["discarded"],
        "detected_posts": detected_posts,
        "fuzzy_match_count": _fuzzy_match_count,
    }


# Cap image analysis so a huge export can't run up an unbounded vision bill.
# In WDG groups ~80 % of listings are photo + caption, so 200 rows per run was
# too low; override with the IMAGE_ANALYSIS_CAP environment variable.
import os as _os
try:
    IMAGE_ANALYSIS_CAP = int(_os.environ.get("IMAGE_ANALYSIS_CAP", "1000"))
except ValueError:
    IMAGE_ANALYSIS_CAP = 1000


def _ambiguous_candidates(row: dict, watch_index: dict) -> list[dict]:
    """Catalog candidates of an unsure row: its `_candidates`, else the codes
    behind an 'Ambiguous match: A, B' review reason."""
    codes: list[str] = [c.get("ws_code") for c in row.get("_candidates") or [] if c.get("ws_code")]
    if not codes:
        reason = row.get("Review Reason") or row.get("_review_reason") or ""
        m = re.search(r'Ambiguous match:\s*([^;]+)', reason)
        if m:
            codes = [c.strip() for c in m.group(1).split(",")]
    candidates = []
    for code in codes:
        watch = watch_index["by_ws_code"].get(code.strip().lower())
        if watch and watch not in candidates:
            candidates.append(watch)
    return candidates


async def _image_analysis_pass(
    matched_rows: list[dict],
    needs_review_rows: list[dict],
    watch_index: dict,
    media_archive: Optional[dict],
    report,
) -> tuple[list[dict], int, int]:
    """Resolve same-reference variants (and missing dates) from listing photos.

    Mutates `matched_rows` (enriched dates) and `needs_review_rows` (rows that
    the image resolved are removed). Returns
    (matched_via_image_rows, analyzed_count, enriched_count).

    Rows the image cannot settle stay exactly where they were — an unclear photo
    never produces an automatic match.
    """
    if not media_archive:
        return [], 0, 0

    from app.services import ai_budget
    from app.services.vision_matching import create_client
    client = create_client()
    if client is None:
        logger.info("image analysis: skipped — no OPENAI_API_KEY configured")
        return [], 0, 0
    if not await ai_budget.allowed():
        logger.info("image analysis: skipped — daily AI budget reached")
        return [], 0, 0

    # --- 1. Ambiguous rows: which catalog variant is it? ---
    variant_targets: list[tuple[int, list[str], list[dict], dict]] = []
    skipped_cap = 0
    for idx, row in enumerate(needs_review_rows):
        attachments = row.get("_attachments") or []
        if not attachments:
            continue
        # Only variant questions: a missing price / phone is not for the photo.
        reason = row.get("Review Reason") or ""
        if re.search(r'No price|No phone|Unknown currency|Discount|outlier', reason, re.IGNORECASE):
            continue
        if len(variant_targets) >= IMAGE_ANALYSIS_CAP:
            skipped_cap += 1
            continue
        candidates = _ambiguous_candidates(row, watch_index)
        if len(candidates) < 2:
            continue
        images = message_images(attachments, media_archive)
        if not images:
            continue
        variant_targets.append((idx, images, candidates, row))

    # --- 2. Matched rows missing the warranty date the photo may show ---
    field_targets: list[tuple[int, list[str], dict]] = []
    for idx, row in enumerate(matched_rows):
        if (row.get("Monat/Jahr") or "").strip():
            continue
        attachments = row.get("_attachments") or []
        if not attachments:
            continue
        images = message_images(attachments, media_archive)
        if not images:
            continue
        field_targets.append((idx, images, row))
        if len(field_targets) >= IMAGE_ANALYSIS_CAP:
            break

    if skipped_cap:
        logger.warning(f"image analysis: IMAGE_ANALYSIS_CAP={IMAGE_ANALYSIS_CAP} reached, "
                       f"{skipped_cap} unsure rows with photos stay in needs review")
    analyzed = len(variant_targets) + len(field_targets)
    if not analyzed:
        logger.info("image analysis: no rows qualified for image analysis")
        return [], 0, 0

    await report(
        "image_analysis", 87,
        f"Analyzing images — {len(variant_targets):,} ambiguous variants, "
        f"{len(field_targets):,} missing dates",
    )
    logger.info(f"image analysis: {len(variant_targets)} variant rows, "
                f"{len(field_targets)} field rows")

    stats = {"calls": 0, "hits": 0, "sent": 0}
    vision_cache_stats.set(stats)
    variant_results = await gather_limited([
        (lambda text=(r.get("Original Text") or r.get("_original_content") or ""),
                imgs=images, cands=candidates:
            disambiguate_variant(client, text, imgs, cands))
        for _, images, candidates, r in variant_targets
    ])

    field_results = await gather_limited([
        (lambda text=(r.get("Original Text") or r.get("_original_content") or ""),
                imgs=images, ws=(r.get("WS-Code") or ""):
            extract_missing_month_year(client, text, imgs, ws))
        for _, images, r in field_targets
    ])

    # Apply variant verdicts: a confident hit becomes a "Matched via Image" row.
    matched_via_image_rows: list[dict] = []
    resolved_indices: list[int] = []
    for (idx, _images, candidates, row), result in zip(variant_targets, variant_results):
        if not result:
            continue
        watch = next(
            (c for c in candidates
             if (c.get("ws_code") or "").lower() == result["ws_code"].lower()),
            None,
        )
        if not watch:
            continue
        observed = result.get("observed") or {}
        observed_str = ", ".join(
            f"{k}: {v}" for k, v in observed.items() if v
        )
        new_row = dict(row)
        for k in ("Review Reason", "_review_reason", "Extracted Ref"):
            new_row.pop(k, None)
        new_row.update({
            "Marke": watch.get("brand", ""),
            "WS-Code": watch.get("ws_code", ""),
            "Image Confidence": result["confidence"],
            "Image Evidence": observed_str or result.get("reason", ""),
            "_candidates": _candidate_meta([watch], "image match", float(result["confidence"])),
        })
        if not new_row.get("Monat/Jahr") and result.get("card_month_year"):
            new_row["Monat/Jahr"] = result["card_month_year"]
            new_row["_date_from_photo"] = True
        matched_via_image_rows.append(new_row)
        resolved_indices.append(idx)

    for idx in sorted(set(resolved_indices), reverse=True):
        needs_review_rows.pop(idx)

    # Apply field verdicts: fill the date in place, the row was already matched.
    enriched = 0
    for (idx, _images, row), result in zip(field_targets, field_results):
        if not result:
            continue
        matched_rows[idx]["Monat/Jahr"] = result["month_year"]
        matched_rows[idx]["_date_from_photo"] = True
        enriched += 1

    logger.info(f"image analysis: {stats['calls']} questions, {stats['hits']} from cache, "
                f"{stats['sent']} sent to the model")
    logger.info(f"image analysis: {len(matched_via_image_rows)} variants resolved, "
                f"{enriched} dates recovered, {analyzed} rows analyzed")
    return matched_via_image_rows, analyzed, enriched


MIN_PEER_DEALERS = 3
_BARE_DOLLAR = re.compile(r'(?<![A-Za-z])\$')
# The currency word may sit right behind the digits ("$728,000.00USDT", "$325kusdt"): no \b there.
_EXPLICIT_DOLLAR = re.compile(
    r'\b(?:US|HK|U|S|SG|AU|CA|NZ)\s?\$|(?<![A-Za-z])USDT?(?![A-Za-z])|(?<![A-Za-z])HKD(?![A-Za-z])|\$\s?(?:US|HK)\b', re.I)


def bare_dollar(text: str) -> bool:
    """The price was written with a plain "$" ("$141000"), not "US$", "HK$" or a currency word."""
    return bool(_BARE_DOLLAR.search(text or "")) and not _EXPLICIT_DOLLAR.search(text or "")


# Pure; the same live offers are the price peers of list after list.
_peer_currency_guessed = functools.lru_cache(maxsize=100_000)(currency_guessed)


async def _load_app_peers(ws_codes: list[str], rates: dict) -> dict[str, list[tuple]]:
    """Active sell offers already in the app for these WS codes, as
    (condition lower, year, price in HKD, dealer) per WS code."""
    from app.models.order import Order
    from app.services import covered_reads
    from app.services import fx as fx_service

    out: dict[str, list[tuple]] = {}
    if not ws_codes:
        return out
    try:
        docs = await covered_reads.read(
            Order.get_motor_collection(),
            {"ws_code": {"$in": ws_codes}, "order_type": "sell", "status": "active",
             "price": {"$gt": 0}, "excluded_from_median": {"$ne": True}},
            {"ws_code": 1, "condition": 1, "year": 1, "price": 1, "currency": 1,
             "whatsapp_phone": 1, "user_id": 1, "source_text": 1},
            covered_reads.BY_WATCH)
        for d in docs:
            if _peer_currency_guessed(d.get("source_text"), d.get("currency"), d.get("whatsapp_phone")):
                continue  # a guessed currency is no basis for switching another price's currency
            hkd = fx_service.convert(d.get("price"), (d.get("currency") or "USD").upper(), "HKD", rates)
            dealer = (d.get("whatsapp_phone") or d.get("user_id") or "").strip()
            if hkd and dealer:
                out.setdefault(d["ws_code"], []).append(
                    ((d.get("condition") or "").lower(), d.get("year"), hkd, dealer))
    except Exception as exc:  # no database (offline runs): no basis, nothing flagged
        logger.warning("price check: app orders not available: %s", exc)
    return out


async def _process_messages_in_thread(loop, messages, mode, watch_index, group_name, ref_month, ref_year,
                                      rates, _report) -> dict:
    """The matching loop in a thread of this process, with progress for the admin generator."""
    from concurrent.futures import ThreadPoolExecutor

    # Shared dict for thread-safe progress updates from the sync worker.
    # The sync function writes to it; we poll it here on the event loop and
    # push updates to MongoDB so the frontend sees real-time progress.
    progress_state = {"percent": 15, "detail": "Starting..."}
    logger.info("process_generation: launching thread pool for message processing...")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = loop.run_in_executor(
            pool,
            _process_messages_sync,
            messages, mode, watch_index, group_name, ref_month, ref_year,
            progress_state, rates,
        )
        last_reported_pct = 15
        poll_count = 0
        while not future.done():
            await asyncio.sleep(1.0)
            poll_count += 1
            pct = progress_state.get("percent", last_reported_pct)
            detail = progress_state.get("detail", "")
            if pct > last_reported_pct:
                last_reported_pct = pct
                logger.info(f"process_generation: thread progress {pct}% — {detail}")
                await _report("processing", pct, detail)
        logger.info(f"process_generation: thread finished after {poll_count} polls")
        return future.result()


# --------------------------------------------------------------------------- #
# Matching in separate processes (PIPELINE_PARSE_PROCESSES)
# --------------------------------------------------------------------------- #
# One Python process runs Python code on one core at a time. With 8 uploads in parallel the
# matching loop kept the web process's core busy and every API request waited (Dec 2026).

_parse_pool_state: dict = {"pool": None}
_index_blob_state: dict = {"index": None, "token": None, "bytes": None}
_child_index: dict = {"token": None, "index": None}


def _parse_pool():
    """The process pool for matching, or None when PIPELINE_PARSE_PROCESSES is 0."""
    from app.core.config import settings

    n = settings.PIPELINE_PARSE_PROCESSES
    if n <= 0:
        return None
    if _parse_pool_state["pool"] is None:
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor

        # spawn: forking a process with running threads (Motor, asyncio) can deadlock the child.
        _parse_pool_state["pool"] = ProcessPoolExecutor(
            max_workers=n, mp_context=multiprocessing.get_context("spawn"), initializer=_child_init)
        logger.info(f"process_generation: matching runs in {n} separate process(es)")
    return _parse_pool_state["pool"]


def _reset_parse_pool() -> None:
    pool = _parse_pool_state["pool"]
    _parse_pool_state["pool"] = None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


def _index_blob(watch_index: dict) -> tuple[str, bytes]:
    """The pickled catalog index and a token for it. Pickled once per index build; each child
    unpickles it once per token (12 MB, ~1 s) and keeps it for the following runs."""
    import pickle
    import uuid

    st = _index_blob_state
    if st["index"] is not watch_index:
        st["bytes"] = pickle.dumps(watch_index, protocol=pickle.HIGHEST_PROTOCOL)
        st["token"] = uuid.uuid4().hex
        st["index"] = watch_index
    return st["token"], st["bytes"]


def _child_init() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def _clear_line_caches() -> None:
    """The per-line caches live for one run: a long-lived process must not keep every export's text."""
    for fn in (remark_rules.fold, ws_normalize.clean, ws_discount.normalize_discount_text, ws_prices._parse_price,
               detect_brand_from_content, _extract_ref_from_line, _reference_tokens):
        fn.cache_clear()


def _process_messages_in_child(token: str, index_bytes: bytes, remark_config, messages: list[dict],
                               mode: str, group_name: str, ref_month: int, ref_year: int,
                               rates: Optional[dict]) -> dict:
    """Runs in a pool process: the module globals the loop reads are set from the parent's run."""
    import pickle

    global _ACTIVE_REMARK_CONFIG, _fuzzy_match_count
    if _child_index["token"] != token:
        _child_index["index"] = pickle.loads(index_bytes)
        _child_index["token"] = token
    _ACTIVE_REMARK_CONFIG = remark_config
    _fuzzy_match_count = 0
    _fuzzy_match_cache.clear()
    _clear_line_caches()
    return _process_messages_sync(messages, mode, _child_index["index"], group_name, ref_month, ref_year,
                                  None, rates)


async def process_generation(
    txt_content: str,
    mode: str,
    ref_month: int,
    ref_year: int,
    group_name: str,
    jsonl_content: Optional[str] = None,
    progress_callback=None,
    media_archive: Optional[dict] = None,
    run_id: Optional[str] = None,
) -> dict:
    """Main processing function. Returns matched_csv, needs_review_csv, and stats.
    progress_callback: optional async callable(stage, percent, detail) for progress updates.

    The CPU-heavy matching loop runs in a thread pool so the event loop stays
    responsive for progress polling, /auth/me, and other HTTP requests."""
    import time
    t_start = time.time()

    async def _report(stage: str, percent: int, detail: str = ""):
        if progress_callback:
            await progress_callback(stage, percent, detail)

    global _fuzzy_match_count, _ACTIVE_REMARK_CONFIG
    _fuzzy_match_count = 0
    _fuzzy_match_cache.clear()
    _clear_line_caches()

    # Remark rules (admin panel) and exchange rates are loaded once per run and
    # handed to the sync worker.
    _ACTIVE_REMARK_CONFIG = await remark_rules.load_remark_config()
    from app.services import fx as fx_service
    try:
        rates = await fx_service.load_rates()
    except Exception as e:  # never fail a run on the rate table
        logger.warning(f"process_generation: fx rates unavailable ({e}), using seed table")
        rates = dict(fx_service.SEED_RATES)

    await _report("building_index", 5, "Building watch index...")
    logger.info("process_generation: building watch index...")
    watch_index = await build_watch_index(jsonl_content) if jsonl_content else await cached_watch_index()
    logger.info(f"process_generation: watch index built ({len(watch_index.get('by_ws_code', {}))} ws_codes, "
                f"{len(watch_index.get('fuzzy_candidates', []))} fuzzy candidates) in {time.time()-t_start:.1f}s")

    await _report("parsing", 10, "Parsing messages...")
    messages = parse_whatsapp_txt(txt_content)
    total_messages = len(messages)
    logger.info(f"process_generation: parsed {total_messages} messages from txt")

    await _report("processing", 15, f"Processing {total_messages:,} messages...")

    loop = asyncio.get_event_loop()
    sync_result = None
    # Automatic runs (no progress to report, catalog index) match in a separate process.
    pool = _parse_pool() if progress_callback is None and not jsonl_content else None
    if pool is not None:
        token, blob = _index_blob(watch_index)
        try:
            sync_result = await loop.run_in_executor(
                pool, _process_messages_in_child, token, blob, _ACTIVE_REMARK_CONFIG,
                messages, mode, group_name, ref_month, ref_year, rates,
            )
            _fuzzy_match_count = sync_result["fuzzy_match_count"]
        except BrokenProcessPool as exc:
            # A child died (out of memory, killed): start a fresh pool next time, run this one here.
            logger.error(f"process_generation: matching process died ({exc}); running in a thread")
            _reset_parse_pool()
            sync_result = None

    # Run CPU-bound matching in a thread pool so the event loop stays free
    if sync_result is None:
        sync_result = await _process_messages_in_thread(
            loop, messages, mode, watch_index, group_name, ref_month, ref_year, rates, _report)

    matched_rows = sync_result["matched_rows"]
    needs_review_rows = sync_result["needs_review_rows"]
    not_in_database_rows = sync_result["not_in_database_rows"]
    aftermarket_rows = sync_result.get("aftermarket_rows", [])
    discarded_rows = sync_result.get("discarded_rows", [])
    detected_posts = sync_result["detected_posts"]

    t_main_loop = time.time()
    logger.info(f"process_generation: main loop done in {t_main_loop-t_start:.1f}s — "
                f"{detected_posts} posts detected, {len(matched_rows)} matched, "
                f"{len(needs_review_rows)} needs_review, {len(not_in_database_rows)} not_in_database, "
                f"{sync_result['fuzzy_match_count']} fuzzy matches")

    await _report(
        "processing", 75,
        f"Main processing done — {len(matched_rows):,} matched, "
        f"{len(needs_review_rows):,} needs review, "
        f"{len(not_in_database_rows):,} not in database",
    )

    # --- AI matching pass: attempt to match remaining "not in database" items ---
    # Each row is sent with its own 5–10 catalog candidates instead of the whole
    # catalog (§4: the whole catalog was ~200k tokens per batch).
    AI_MATCHING_CAP = 3000
    AI_MATCHING_TIMEOUT = 180  # seconds

    ai_matched_count = 0
    ai_suggested_additions = []  # Watches not in catalog but identified by AI
    unmatched_for_ai = []
    unmatched_indices = []

    for i, row in enumerate(not_in_database_rows):
        content_i = row.get("_original_content", "")
        brand_i = row.get("Marke") or None
        unmatched_for_ai.append({
            "index": len(unmatched_for_ai),
            "content": content_i,
            "brand_hint": brand_i,
            "candidates": [w["ws_code"] for w in shortlist_candidates(content_i, watch_index, brand_i, limit=10)],
        })
        unmatched_indices.append(i)

    if unmatched_for_ai:
        total_unmatched = len(unmatched_for_ai)
        if total_unmatched > AI_MATCHING_CAP:
            logger.info(f"process_generation: capping AI matching from {total_unmatched} to {AI_MATCHING_CAP} items")
            unmatched_for_ai = unmatched_for_ai[:AI_MATCHING_CAP]
            unmatched_indices = unmatched_indices[:AI_MATCHING_CAP]

        ai_count = len(unmatched_for_ai)
        skipped = total_unmatched - ai_count
        skip_msg = f" ({skipped:,} skipped)" if skipped else ""
        await _report("ai_matching", 80, f"AI matching {ai_count:,} unmatched items...{skip_msg}")
        t_ai_start = time.time()
        ai_results = await batch_ai_match(unmatched_for_ai, watch_index, timeout=AI_MATCHING_TIMEOUT)
        logger.info(f"process_generation: AI matching done in {time.time()-t_ai_start:.1f}s — {len(ai_results)} results")
        if len(ai_results) < ai_count:
            await _report("ai_matching", 85,
                          f"AI answered {len(ai_results):,} of {ai_count:,} items — the rest keep their parsed result")

        ai_lookup = {r["index"]: r for r in ai_results}
        indices_to_remove = []
        indices_to_move_to_review = []
        for ai_idx, nid_idx in enumerate(unmatched_indices):
            if ai_idx not in ai_lookup:
                continue
            result = ai_lookup[ai_idx]
            confidence = result.get("confidence", 0)
            row = not_in_database_rows[nid_idx]
            original_content = row.get("_original_content", "")
            watch = result.get("watch")

            def _note(text: str) -> None:
                row["Review Reason"] = f"{row.get('Review Reason', '')}; {text}" if row.get("Review Reason") else text
                row["_review_reason"] = row["Review Reason"]

            if confidence < 80:
                _note(f"AI suggestion ({confidence}%): {result.get('ai_ws_code', '?')}")
                if watch:
                    row["_candidates"] = _candidate_meta([watch], "AI suggestion", float(confidence)) + [
                        c for c in row.get("_candidates", []) if c["ws_code"] != watch["ws_code"]][:2]
                indices_to_move_to_review.append(nid_idx)
                continue

            if watch is None:
                # Identified, but not a catalog watch: review it and offer it as a
                # catalog addition (the CSV import matches ws_codes strictly).
                ai_ws = result.get("ai_ws_code", "")
                _note(f"AI identified {ai_ws or '?'} ({confidence}%), not in catalog")
                indices_to_move_to_review.append(nid_idx)
                if ai_ws and result.get("ai_brand"):
                    ai_suggested_additions.append({
                        "brand": result.get("ai_brand", ""),
                        "suggested_ws_code": ai_ws,
                        "model": result.get("ai_model", ""),
                        "reference": ai_ws.split()[0],
                        "confidence": confidence,
                        "example_line": original_content[:200],
                    })
                continue

            if not _line_names_watch(original_content, watch):
                # The AI picked a catalogue watch whose reference the text does not literally name (an
                # uncatalogued reference mapped to a similar one): a suggestion for the reviewer, never a match.
                _note(f"AI suggestion ({confidence}%): {watch['ws_code']} — reference not written in the text")
                row["_candidates"] = _candidate_meta([watch], "AI suggestion", float(confidence)) + [
                    c for c in row.get("_candidates", []) if c["ws_code"] != watch["ws_code"]][:2]
                indices_to_move_to_review.append(nid_idx)
                continue
            row["WS-Code"] = watch["ws_code"]
            row["Marke"] = watch["brand"]
            row["_candidates"] = _candidate_meta([watch], "AI match", float(confidence))
            row["_ai_reason"] = f"AI match ({confidence}%)"
            row.pop("Review Reason", None)
            row.pop("_review_reason", None)
            row.pop("Extracted Ref", None)
            problems = []
            if mode == "WTS" and not row.get("Preis"):
                problems.append("No price found for WTS post")
            if row.get("Preis"):
                ok, why = validate_price(row["Preis"].split()[0], watch["brand"])
                if not ok:
                    problems.append(why)
            if problems:
                row["Review Reason"] = "; ".join(problems)
                indices_to_move_to_review.append(nid_idx)
                continue
            matched_rows.append(row)
            indices_to_remove.append(nid_idx)
            ai_matched_count += 1

        move_set = set(indices_to_move_to_review)
        remove_set = set(indices_to_remove)
        for idx in sorted(move_set | remove_set, reverse=True):
            row = not_in_database_rows[idx]
            if idx in move_set:
                needs_review_rows.append(row)
            not_in_database_rows.pop(idx)

    # ─── AI verification pass ───
    # Re-check every matched row and every needs_review row. AI may:
    #   - Keep (high confidence): leave untouched
    #   - Flip (confidence >= 95): correct the ws_code / price / currency
    #   - Demote (confidence < 80): move to needs_review with AI reason
    # Skipped if OPENAI_API_KEY is missing.
    try:
        from app.core.config import settings as _settings  # type: ignore
        _ai_enabled = bool(getattr(_settings, 'OPENAI_API_KEY', None))
    except Exception:
        _ai_enabled = False

    if _ai_enabled and (matched_rows or needs_review_rows):
        await _report("ai_verification", 86, "AI verifying matches and prices...")
        verify_items: list[dict] = []
        # Tag each source row so we can apply the verdict back. Tier markers:
        #   ("matched", row_index) or ("review", row_index)
        verify_sources: list[tuple[str, int]] = []
        for i, row in enumerate(matched_rows):
            price_parts = (row.get("Preis") or "").split()
            cur_price = price_parts[0] if price_parts else None
            cur_currency = price_parts[1] if len(price_parts) > 1 else None
            verify_items.append({
                "index": len(verify_items),
                "original_text": row.get("Original Text", "")[:400],
                "current_ws_code": row.get("WS-Code"),
                "current_price": cur_price,
                "current_currency": cur_currency,
                "candidates": [row.get("WS-Code")] if row.get("WS-Code") else [],
                "brand_hint": row.get("Marke"),
            })
            verify_sources.append(("matched", i))
        for i, row in enumerate(needs_review_rows):
            price_parts = (row.get("Preis") or "").split()
            cur_price = price_parts[0] if price_parts else None
            cur_currency = price_parts[1] if len(price_parts) > 1 else None
            # Try to harvest candidate ws_codes from the review reason
            reason = row.get("Review Reason", "") or ""
            candidates = []
            m = re.search(r'Ambiguous match:\s*([^;]+)', reason)
            if m:
                candidates = [c.strip() for c in m.group(1).split(",") if c.strip()]
            for c in row.get("_candidates") or []:
                if c.get("ws_code") and c["ws_code"] not in candidates:
                    candidates.append(c["ws_code"])
            if row.get("WS-Code") and row["WS-Code"] not in candidates:
                candidates.insert(0, row["WS-Code"])
            verify_items.append({
                "index": len(verify_items),
                "original_text": (row.get("Original Text") or row.get("_original_content") or "")[:400],
                "current_ws_code": row.get("WS-Code") or None,
                "current_price": cur_price,
                "current_currency": cur_currency,
                "candidates": candidates,
                "brand_hint": row.get("Marke"),
            })
            verify_sources.append(("review", i))

        verify_cap = min(len(verify_items), AI_MATCHING_CAP)
        if verify_cap < len(verify_items):
            logger.info(f"process_generation: capping AI verification from {len(verify_items)} to {verify_cap}")
            verify_items = verify_items[:verify_cap]
            verify_sources = verify_sources[:verify_cap]

        # Rows without a verdict (timeout, failed batch) keep their
        # deterministic result.
        verify_results = await batch_ai_verify(verify_items, watch_index, mode, timeout=AI_MATCHING_TIMEOUT)

        verdict_lookup = {v.get("index"): v for v in verify_results if v.get("index") is not None}

        # Apply verdicts. Collect indices to move so we don't mutate during iteration.
        matched_to_demote: list[int] = []
        for verdict_idx, (tier, row_idx) in enumerate(verify_sources):
            verdict = verdict_lookup.get(verdict_idx)
            if not verdict:
                continue
            action = verdict.get("action")
            conf = verdict.get("confidence", 0)
            new_ws = (verdict.get("ws_code") or "").strip()
            new_price = verdict.get("price")
            new_currency = verdict.get("currency")
            reason = verdict.get("reason") or ""

            # A ws_code the catalog does not know would leave the row
            # unimportable (the CSV import matches ws_codes strictly), so the AI
            # may only move a row to a catalog watch.
            cat_watch = watch_index["by_ws_code"].get(new_ws.lower()) if new_ws else None

            # Never accept a price that is not in the text (7118/1200R … 177000usdt
            # must not become 7,118 USD).
            src_row = matched_rows[row_idx] if tier == "matched" else needs_review_rows[row_idx]
            src_text = src_row.get("_original_content") or src_row.get("Original Text") or ""
            if new_price and not price_in_text(str(new_price), src_text):
                if new_price:
                    logger.info(f"AI verify: ignoring price {new_price} not found in text")
                new_price = None
                new_currency = None
            # Nor the list price when the row holds the discounted one ("64800 -38" is 40,176, a number that
            # stands nowhere in the text: Dec 30, the AI put 64,800 back).
            if new_price and _is_discount_base(str(new_price), src_text, src_row.get("Preis")):
                logger.info(f"AI verify: ignoring list price {new_price}, the row holds the discounted price")
                new_price = None
                new_currency = None

            if tier == "matched":
                row = matched_rows[row_idx]
                if action == "flip" and conf >= 95 and cat_watch and not _line_names_watch(src_text, cat_watch):
                    row["Review Reason"] = (
                        f"AI suggests {cat_watch['ws_code']} ({conf}%), reference not written in the text"
                        if not row.get("Review Reason") else
                        f"{row['Review Reason']}; AI suggests {cat_watch['ws_code']} ({conf}%), reference not written in the text")
                    matched_to_demote.append(row_idx)
                elif action == "flip" and conf >= 95 and cat_watch:
                    row["WS-Code"] = cat_watch["ws_code"]
                    row["Marke"] = cat_watch["brand"]
                    row["_ai_reason"] = f"AI verify ({conf}%): {reason}"
                    if new_price and new_currency:
                        row["Preis"] = f"{_format_price(str(new_price)) or new_price} {_canonicalize_currency(str(new_currency))}"
                    elif new_price:
                        row["Preis"] = _format_price(str(new_price)) or str(new_price)
                elif action == "demote" and conf < 80:
                    row["Review Reason"] = (
                        f"AI demoted ({conf}%): {reason}" if not row.get("Review Reason")
                        else f"{row['Review Reason']}; AI demoted ({conf}%): {reason}"
                    )
                    matched_to_demote.append(row_idx)
                # 'keep' → do nothing; ignore flips below threshold (too risky)
            else:  # tier == "review"
                row = needs_review_rows[row_idx]
                if action in ("keep", "flip") and conf >= 80 and cat_watch:
                    # The AI pick is offered as the first suggestion; the WS-Code
                    # is not pre-filled while the variant is open.
                    cands = [c for c in row.get("_candidates") or [] if c.get("ws_code") != cat_watch["ws_code"]]
                    row["_candidates"] = _candidate_meta([cat_watch], f"AI: {reason}", float(conf)) + cands
                    row["Marke"] = row.get("Marke") or cat_watch["brand"]
                    if new_price and new_currency:
                        row["Preis"] = f"{_format_price(str(new_price)) or new_price} {_canonicalize_currency(str(new_currency))}"
                else:
                    # Append AI reason to existing review reason
                    ai_note = f"AI ({conf}%): {reason}"
                    row["Review Reason"] = (
                        ai_note if not row.get("Review Reason")
                        else f"{row['Review Reason']}; {ai_note}"
                    )

        # Move demoted matched rows to needs_review (process in reverse)
        for idx in sorted(set(matched_to_demote), reverse=True):
            needs_review_rows.append(matched_rows[idx])
            matched_rows.pop(idx)

        logger.info(f"AI verification applied: {len(verdict_lookup)} verdicts, {len(matched_to_demote)} demoted")

    # --- Matching rules (admin page): run after the AI, before the price checks ---
    rule_counts: dict = {}
    try:
        from app.services import matching_rules as _mr
        _ruleset = await _mr.load_ruleset()
        rule_counts = _mr.apply_to_buckets(_ruleset, mode, matched_rows, needs_review_rows, discarded_rows)
        if rule_counts:
            logger.info(f"process_generation: matching rules decided {sum(rule_counts.values())} row(s): {rule_counts}")
    except Exception as e:  # a broken rule never stops a run
        _ruleset = None
        logger.warning(f"process_generation: matching rules skipped: {e}")

    # Generate suggested-additions CSV (watches identified by AI but not in catalog)
    suggested_csv = ""
    unique_suggestions = []
    if ai_suggested_additions:
        # Deduplicate suggestions by suggested_ws_code
        seen_suggestions = set()
        for s in ai_suggested_additions:
            key = s["suggested_ws_code"].lower()
            if key not in seen_suggestions:
                unique_suggestions.append(s)
                seen_suggestions.add(key)

        sug_output = io.StringIO()
        sug_headers = ["brand", "suggested_ws_code", "model", "reference", "confidence", "example_line"]
        sug_writer = csv.DictWriter(sug_output, fieldnames=sug_headers)
        sug_writer.writeheader()
        for s in sorted(unique_suggestions, key=lambda x: x["confidence"], reverse=True):
            sug_writer.writerow(s)
        suggested_csv = sug_output.getvalue()

    # --- Cross-currency normalization pass ---
    # Rationale: a bare "$550K" from a contact-name sender (no phone → country
    # unknown) gets labelled USD, while the identical listing from a phoned
    # sender gets HKD. When the same ws_code + numeric value appears in a group
    # under the group's dominant currency, flip the minority-currency row.
    def _parse_preis(preis: str) -> tuple[Optional[str], Optional[str]]:
        if not preis:
            return None, None
        parts = preis.split()
        if len(parts) >= 2:
            return parts[0], parts[1]
        return (parts[0] if parts else None), None

    # Build per-group currency tallies from matched rows (ground truth — these
    # had enough context to be confidently matched). Needs_review rows are
    # noisier and excluded from the tally.
    group_currency_counts: dict[str, dict[str, int]] = {}
    for row in matched_rows:
        grp = row.get("Gruppe") or ""
        _p, cur = _parse_preis(row.get("Preis") or "")
        if not cur:
            continue
        group_currency_counts.setdefault(grp, {})
        group_currency_counts[grp][cur] = group_currency_counts[grp].get(cur, 0) + 1

    # Index: (group, ws_code, numeric_value) → currencies present (from matched rows)
    value_index: dict[tuple[str, str, str], set[str]] = {}
    for row in matched_rows:
        grp = row.get("Gruppe") or ""
        ws = (row.get("WS-Code") or "").lower()
        num, cur = _parse_preis(row.get("Preis") or "")
        if not ws or not num or not cur:
            continue
        key = (grp, ws, num)
        value_index.setdefault(key, set()).add(cur)

    def _maybe_flip(row: dict) -> bool:
        grp = row.get("Gruppe") or ""
        ws = (row.get("WS-Code") or "").lower()
        num, cur = _parse_preis(row.get("Preis") or "")
        if not ws or not num or not cur:
            return False
        counts = group_currency_counts.get(grp, {})
        if not counts:
            return False
        dominant = max(counts.items(), key=lambda kv: kv[1])[0]
        if cur == dominant:
            return False
        cur_count = counts.get(cur, 0)
        dom_count = counts.get(dominant, 0)
        # Require dominant clearly wins: either 3x the minority OR minority is
        # exactly this row (cur_count <= 1 means no other row votes for cur).
        if dom_count < 3 or (cur_count > 1 and dom_count < cur_count * 3):
            return False
        peer_currencies = value_index.get((grp, ws, num), set())
        if dominant in peer_currencies:
            row["Preis"] = f"{num} {dominant}"
            return True
        return False

    flipped_count = 0
    for row in matched_rows:
        if _maybe_flip(row):
            flipped_count += 1
    for row in needs_review_rows:
        if _maybe_flip(row):
            flipped_count += 1

    if flipped_count:
        logger.info(f"process_generation: cross-currency normalized {flipped_count} matched rows")

    # Missing-year rows are kept in matched. Year is a quality signal but not
    # a blocker — a watch with price + condition + remarks is still a useful
    # listing even without a warranty date. The year-based price-outlier check
    # already handles the downstream "is this price sane" question.

    # --- Outlier price detection ---
    # Year-based check first (peers = same ws_code + same condition + same year),
    # with a global-median fallback for rows that have no year-based peers at all.
    # Catches: (a) currency misclassifications (USD 140k vs HKD 140k ≈ 8× drift),
    # (b) wildly-off dealer typos (260k for 5712/1R when 2018 market is ~1.8M+),
    # (c) single-row currency defaults that don't match the group consensus.
    # Central rate table (app.services.fx), loaded once at the start of the run.
    def _to_hkd(num: str, cur: str) -> Optional[float]:
        try:
            amount = float(num.replace(',', ''))
        except ValueError:
            return None
        return fx_service.convert(amount, (cur or "USD").upper(), "HKD", rates)

    def _extract_year(my: str) -> Optional[int]:
        """Extract 4-digit year from the Monat/Jahr field.
        Handles '02/26', 'N3/2026', '2025', '2025+', '11-2024', etc."""
        if not my:
            return None
        m = re.search(r'((?:19|20)\d{2})', my)
        if m:
            return int(m.group(1))
        m = re.search(r'/(\d{2})(?:\+|$)', my)
        if m:
            return expand_year(int(m.group(1)))
        m = re.match(r'^(\d{2})(?:/|\+|$)', my)
        if m:
            yy = int(m.group(1))
            if 10 <= yy <= 35:
                return 2000 + yy
        return None

    # Peers come from the orders already in the app, never from this file: a misread
    # price in the upload became the median and held four correct offers as outliers
    # (test chats, Nov 2026). One value per dealer (their median), converted to HKD;
    # a basis needs at least MIN_PEER_DEALERS different dealers.
    ws_codes = sorted({(r.get("WS-Code") or "").strip() for r in matched_rows} - {""})
    app_peers = await _load_app_peers(ws_codes, rates)

    def _basis(values_by_dealer: dict[str, list[float]]) -> Optional[float]:
        if len(values_by_dealer) < MIN_PEER_DEALERS:
            return None
        per_dealer = sorted(sorted(v)[len(v) // 2] for v in values_by_dealer.values())
        return per_dealer[len(per_dealer) // 2]

    def _app_median(ws: str, cond: str, year: Optional[int]) -> tuple[Optional[float], Optional[str], float]:
        """(median HKD, label, tolerance): same year, else the nearest year (±10),
        else the WS code overall (wide band)."""
        rows = app_peers.get(ws) or []
        if year is not None:
            for offset in [0] + [o for k in range(1, 11) for o in (k, -k)]:
                by_dealer: dict[str, list[float]] = {}
                for p_cond, p_year, p_hkd, dealer in rows:
                    # no condition stated: every condition counts (same rule as price_flags)
                    if (not cond or p_cond == cond) and p_year == year + offset:
                        by_dealer.setdefault(dealer, []).append(p_hkd)
                med = _basis(by_dealer)
                if med:
                    label = f"{year}" if offset == 0 else f"{year + offset} (nearest to {year})"
                    return med, label, (0.25 if offset == 0 else 0.35)
        by_dealer = {}
        for _, _, p_hkd, dealer in rows:
            by_dealer.setdefault(dealer, []).append(p_hkd)
        med = _basis(by_dealer)
        return (med, None, 0.0) if med else (None, None, 0.0)

    def _fits(v: float, med: float, label: Optional[str], tolerance: float) -> bool:
        if label is None:  # WS-code-wide fallback: only gross errors
            return 0.33 <= v / med <= 3.0
        return med * (1 - tolerance) <= v <= med * (1 + tolerance)

    outlier_indices: list[int] = []
    dollar_flips = 0
    for idx, row in enumerate(matched_rows):
        ws = (row.get("WS-Code") or "").strip()
        cond = (row.get("Zustand") or "").strip().lower()
        num, _, cur = (row.get("Preis") or "").partition(' ')
        if not ws or not num or not cur:
            continue
        v = _to_hkd(num, cur)
        if v is None:
            continue
        year = _extract_year(row.get("Monat/Jahr") or "")
        med, label, tolerance = _app_median(ws, cond, year)
        if not med or _fits(v, med, label, tolerance):
            continue
        # A bare "$" is HKD or USD (factor ~7.8): when the app median fits only the
        # other one, the median decides.
        if cur.upper() in ("HKD", "USD") and bare_dollar(row.get("Original Text") or ""):
            other = "USD" if cur.upper() == "HKD" else "HKD"
            v_other = _to_hkd(num, other)
            if v_other is not None and _fits(v_other, med, label, tolerance):
                row["Preis"] = f"{num} {other}"
                dollar_flips += 1
                continue
        if label is not None:
            reason = (
                f"Price outlier: {num} {cur} (~{int(v):,} HKD) outside "
                f"{int(tolerance*100)}% of app median {int(med):,} HKD "
                f"for {ws} {cond or '?'} {label}"
            )
        else:
            reason = (
                f"Price outlier: {num} {cur} (~{int(v):,} HKD) vs app median "
                f"~{int(med):,} HKD for {ws}"
            )
        row["_review_reason"] = reason
        row["Review Reason"] = reason
        row["_original_content"] = row.get("Original Text", "")
        outlier_indices.append(idx)
    if dollar_flips:
        logger.info(f"process_generation: {dollar_flips} '$' price(s) re-read by the app median")

    for idx in sorted(set(outlier_indices), reverse=True):
        needs_review_rows.append(matched_rows[idx])
        matched_rows.pop(idx)

    if outlier_indices:
        logger.info(f"process_generation: flagged {len(outlier_indices)} price outliers")

    # ─── Image-based variant disambiguation ───
    # Runs only when a media archive was uploaded, and only on the rows text
    # parsing could not settle on its own. Everything already matched from text
    # is left untouched.
    matched_via_image_rows, image_analyzed_count, image_enriched_count = await _image_analysis_pass(
        matched_rows=matched_rows,
        needs_review_rows=needs_review_rows,
        watch_index=watch_index,
        media_archive=media_archive,
        report=_report,
    )

    if _ruleset is not None and matched_via_image_rows:
        try:
            more = _mr.apply_to_buckets(_ruleset, mode, matched_via_image_rows, needs_review_rows,
                                        discarded_rows, include_review=False)
            for k, v in more.items():
                rule_counts[k] = rule_counts.get(k, 0) + v
        except Exception as e:
            logger.warning(f"process_generation: matching rules on image rows skipped: {e}")
    if rule_counts:
        try:
            await _mr.record_hits(rule_counts)
        except Exception as e:
            logger.warning(f"process_generation: rule counters not saved: {e}")

    await _report("dedup", 88, "Deduplicating rows...")

    # --- Dedup matched rows: (ws_code, phone, price, currency, month_year) ---
    # Keep most recent per dedup key
    await _report("dedup", 90, "Deduplicating matched rows...")

    dedup_map = {}
    for row in matched_rows:
        price_parts = row["Preis"].split() if row["Preis"] else ["", ""]
        price_num = price_parts[0] if price_parts else ""
        currency = price_parts[1] if len(price_parts) > 1 else ""
        key = _make_dedup_key(
            row["WS-Code"],
            row["Nummer"],
            price_num,
            currency,
            row["Monat/Jahr"],
        )
        existing = dedup_map.get(key)
        if existing is None:
            dedup_map[key] = row
        else:
            # Keep the one with the later timestamp
            existing_ts = existing.get("Nachricht gepostet am", "")
            new_ts = row.get("Nachricht gepostet am", "")
            if new_ts > existing_ts:
                dedup_map[key] = row

    deduped_count = len(matched_rows) - len(dedup_map)
    matched_rows = list(dedup_map.values())
    if deduped_count > 0:
        logger.info(f"process_generation: deduped {deduped_count} matched rows")

    # Dedup needs-review rows similarly
    nr_dedup_map = {}
    for row in needs_review_rows:
        price_parts = row.get("Preis", "").split() if row.get("Preis") else ["", ""]
        price_num = price_parts[0] if price_parts else ""
        currency = price_parts[1] if len(price_parts) > 1 else ""
        key = _make_dedup_key(
            row.get("WS-Code", ""),
            row.get("Nummer", ""),
            price_num,
            currency,
            row.get("Monat/Jahr", ""),
        )
        # For needs-review, also include extracted ref in key to avoid merging different watches
        extracted_ref = row.get("Extracted Ref", "")
        if extracted_ref and not row.get("WS-Code"):
            key = f"{key}|{extracted_ref.lower()}"

        existing = nr_dedup_map.get(key)
        if existing is None:
            nr_dedup_map[key] = row
        else:
            existing_ts = existing.get("Nachricht gepostet am", "")
            new_ts = row.get("Nachricht gepostet am", "")
            if new_ts > existing_ts:
                nr_dedup_map[key] = row

    nr_deduped = len(needs_review_rows) - len(nr_dedup_map)
    needs_review_rows = list(nr_dedup_map.values())
    if nr_deduped > 0:
        logger.info(f"process_generation: deduped {nr_deduped} needs-review rows")

    # Dedup not_in_database rows using the same strategy as needs_review
    nid_dedup_map = {}
    for row in not_in_database_rows:
        price_parts = row.get("Preis", "").split() if row.get("Preis") else ["", ""]
        price_num = price_parts[0] if price_parts else ""
        currency = price_parts[1] if len(price_parts) > 1 else ""
        key = _make_dedup_key(
            row.get("WS-Code", ""),
            row.get("Nummer", ""),
            price_num,
            currency,
            row.get("Monat/Jahr", ""),
        )
        extracted_ref = row.get("Extracted Ref", "")
        if extracted_ref and not row.get("WS-Code"):
            key = f"{key}|{extracted_ref.lower()}"

        existing = nid_dedup_map.get(key)
        if existing is None:
            nid_dedup_map[key] = row
        else:
            existing_ts = existing.get("Nachricht gepostet am", "")
            new_ts = row.get("Nachricht gepostet am", "")
            if new_ts > existing_ts:
                nid_dedup_map[key] = row

    nid_deduped = len(not_in_database_rows) - len(nid_dedup_map)
    not_in_database_rows = list(nid_dedup_map.values())
    if nid_deduped > 0:
        logger.info(f"process_generation: deduped {nid_deduped} not-in-database rows")

    await _report("generating_csv", 95, "Generating CSV files...")

    structured_rows = {
        "matched": [_structured_row(r) for r in matched_rows],
        "matched_via_image": [_structured_row(r) for r in matched_via_image_rows],
        "needs_review": [_structured_row(r) for r in needs_review_rows],
        "not_in_database": [_structured_row(r) for r in not_in_database_rows],
        "discarded": [_structured_row(r) for r in discarded_rows],
        "aftermarket": [_structured_row(r) for r in aftermarket_rows],
    }

    matched_csv = _rows_to_csv(matched_rows)
    needs_review_csv = _rows_to_csv(needs_review_rows)
    not_in_database_csv = _rows_to_csv(not_in_database_rows)
    matched_via_image_csv = _rows_to_csv(matched_via_image_rows)
    aftermarket_csv = _rows_to_csv(aftermarket_rows)
    discarded_csv = _rows_to_csv([dict(r, **{"Discard Reason": r.get("_discard_reason") or ""})
                                  for r in discarded_rows])

    logger.info(f"process_generation: COMPLETE in {time.time()-t_start:.1f}s — "
                f"{len(matched_rows)} matched, {len(needs_review_rows)} needs_review, "
                f"{len(not_in_database_rows)} not_in_database, "
                f"{len(matched_via_image_rows)} matched_via_image, "
                f"{len(aftermarket_rows)} aftermarket, {len(discarded_rows)} discarded, "
                f"{_fuzzy_match_count} fuzzy, {ai_matched_count} AI")

    total_rows = (len(matched_rows) + len(needs_review_rows)
                  + len(not_in_database_rows) + len(matched_via_image_rows))

    return {
        # In memory only: written to GridFS they were ~10 MB per run, read once and deleted, and the
        # writes alone made ~27 GB of oplog a day and filled the Atlas disk (Dec 2026).
        "structured_rows": structured_rows,
        "matched_csv": matched_csv,
        "needs_review_csv": needs_review_csv,
        "not_in_database_csv": not_in_database_csv,
        "matched_via_image_csv": matched_via_image_csv,
        "aftermarket_csv": aftermarket_csv,
        "discarded_csv": discarded_csv,
        "suggested_additions_csv": suggested_csv,
        "rows": structured_rows,
        "matched_via_image_count": len(matched_via_image_rows),
        "image_analyzed_count": image_analyzed_count,
        "image_enriched_count": image_enriched_count,
        "total_messages": total_rows,
        "detected_posts": total_rows,
        "matched_count": len(matched_rows),
        "needs_review_count": len(needs_review_rows),
        "not_in_database_count": len(not_in_database_rows),
        "aftermarket_count": len(aftermarket_rows),
        "discarded_count": len(discarded_rows),
        "fuzzy_matched_count": _fuzzy_match_count,
        "ai_matched_count": ai_matched_count,
        "suggested_additions_count": len(unique_suggestions) if ai_suggested_additions else 0,
    }


# --- Structured output (generator → pipeline contract) -------------------------

def _structured_row(row: dict) -> dict:
    """CSV fields of a row plus `_meta` for the pipeline / approval page."""
    out = {k: v for k, v in row.items() if not k.startswith("_")}
    attachments = row.get("_attachments") or []
    out["_meta"] = {
        "source_text": row.get("_original_content") or row.get("Original Text") or "",
        "message_text": row.get("_message_text") or "",
        "sender_phone": row.get("_sender_phone"),
        "timestamp": row.get("_timestamp"),
        "group_name": row.get("_group") or row.get("Gruppe") or "",
        "image_file": attachments[0] if attachments else None,
        "image_files": list(attachments),
        "candidates": list(row.get("_candidates") or [])[:4],
        "discard_reason": row.get("_discard_reason"),
        "currency_unknown": bool(row.get("_currency_unknown")),
        "ai_reason": row.get("_ai_reason"),
        "review_reason": row.get("Review Reason") or row.get("_review_reason"),
        "rule_id": row.get("_rule_id"),
        "rule_review": bool(row.get("_rule_review")),
        # the date was read off the warranty card in the photo (the "_" keys above are dropped from the row)
        "date_from_photo": bool(row.get("_date_from_photo")),
    }
    return out


def _rows_gridfs_bucket():
    from motor.motor_asyncio import AsyncIOMotorGridFSBucket
    from app.models.wtb_wts import WtbWtsRun
    db = WtbWtsRun.get_motor_collection().database
    return AsyncIOMotorGridFSBucket(db, bucket_name="wtb_wts_files")


async def _gridfs_put_text(content: str, filename: str) -> str:
    file_id = await _rows_gridfs_bucket().upload_from_stream(filename, content.encode("utf-8"))
    return str(file_id)


async def _gridfs_get_text(file_id: str) -> str:
    from bson import ObjectId
    stream = await _rows_gridfs_bucket().open_download_stream(ObjectId(file_id))
    return (await stream.read()).decode("utf-8")


# Rows of pipeline runs, from the generator to the pipeline in the same process: run id -> rows.
_run_rows: dict[str, dict] = {}


async def store_run_rows(run_id, rows: dict[str, list[dict]]) -> str:
    """Store the per-run JSON rows in GridFS and link them on the run."""
    from beanie import PydanticObjectId
    from app.models.wtb_wts import WtbWtsRun
    payload = json.dumps({k: rows.get(k, []) for k in BUCKETS}, ensure_ascii=False, default=str)
    file_id = await _gridfs_put_text(payload, f"rows-{run_id}.json")
    await WtbWtsRun.find_one(WtbWtsRun.id == PydanticObjectId(str(run_id))).update(
        {"$set": {"rows_json_gridfs_id": file_id}})
    return file_id


async def load_run_rows(run_id) -> dict[str, list[dict]]:
    """Rows of a run by bucket: matched, matched_via_image, needs_review,
    not_in_database, discarded, aftermarket. Each row = CSV fields + `_meta`."""
    from beanie import PydanticObjectId
    from bson import ObjectId
    from app.models.wtb_wts import WtbWtsRun
    empty = {k: [] for k in BUCKETS}
    kept = _run_rows.get(str(run_id))
    if kept is not None:
        return {k: list(kept.get(k) or []) for k in BUCKETS}
    run = await WtbWtsRun.get(PydanticObjectId(str(run_id)))
    if not run or not run.rows_json_gridfs_id:
        return empty
    data = json.loads(await _gridfs_get_text(run.rows_json_gridfs_id))
    return {k: list(data.get(k) or []) for k in BUCKETS}


async def discard_run_rows(run_id) -> None:
    """Delete a run's rows JSON once the pipeline has read it. Nothing else reads
    it, and at ~10 MB per run it filled the database."""
    from beanie import PydanticObjectId
    from bson import ObjectId
    from app.models.wtb_wts import WtbWtsRun
    if _run_rows.pop(str(run_id), None) is not None:
        return
    run = await WtbWtsRun.get(PydanticObjectId(str(run_id)))
    if not run or not run.rows_json_gridfs_id:
        return
    try:
        await _rows_gridfs_bucket().delete(ObjectId(run.rows_json_gridfs_id))
    except Exception as exc:  # already gone
        logger.debug("rows json %s not deleted: %s", run.rows_json_gridfs_id, exc)
    await WtbWtsRun.find_one(WtbWtsRun.id == run.id).update({"$set": {"rows_json_gridfs_id": None}})


async def cleanup_stale_run_rows(older_than: timedelta = timedelta(hours=1)) -> int:
    """Delete rows JSON files older than ``older_than``: left behind by interrupted
    runs, or written before rows were deleted after reading. A run's rows are read
    within minutes of it finishing.

    Deletes only, never updates the runs: Atlas still allows deletes when the
    cluster is over its storage quota, so this is what gets it back under."""
    from bson import ObjectId
    from app.models.wtb_wts import WtbWtsRun
    files = WtbWtsRun.get_motor_collection().database["wtb_wts_files.files"]
    cutoff = datetime.utcnow() - older_than
    stale = await files.find(
        {"filename": {"$regex": "^rows-"}, "uploadDate": {"$lt": cutoff}}, {"_id": 1}
    ).to_list(None)
    bucket = _rows_gridfs_bucket()
    for doc in stale:
        try:
            await bucket.delete(ObjectId(str(doc["_id"])))
        except Exception as exc:  # already gone
            logger.debug("rows json %s not deleted: %s", doc["_id"], exc)
    return len(stale)


async def run_generator_on_export(
    chat_txt: str,
    media: Optional[dict[str, bytes]],
    group_name: str,
    mode: str,
    ref_month: int,
    ref_year: int,
    imported_by: str,
) -> str:
    """Run the generator on one exported chat and return the run id.

    Runs to completion (no background task): creates a WtbWtsRun, stores the CSVs
    and the structured rows, and marks the run completed (or failed, re-raising).
    `media` maps attachment file names to bytes (the <group>_Medien.zip content).
    """
    from app.models.wtb_wts import GenerationMode, RunStatus, WtbWtsRun

    gen_mode = GenerationMode(mode.lower())
    run = WtbWtsRun(
        filename=f"{group_name}.txt",
        group_name=group_name,
        mode=gen_mode,
        reference_month=ref_month,
        reference_year=ref_year,
        status=RunStatus.PROCESSING,
        imported_by=imported_by,
        imported_by_name="pipeline",
    )
    await run.insert()
    media_archive = {k.rsplit("/", 1)[-1].lower(): v for k, v in (media or {}).items()} or None
    try:
        result = await process_generation(
            txt_content=chat_txt, mode=gen_mode.value.upper(), ref_month=ref_month, ref_year=ref_year,
            group_name=group_name, media_archive=media_archive, run_id=str(run.id),
        )
        # load_run_rows reads them, discard_run_rows drops them
        _run_rows[str(run.id)] = result.get("structured_rows") or {k: [] for k in BUCKETS}
        while len(_run_rows) > 200:  # a reader that failed before discarding: never grow without bound
            _run_rows.pop(next(iter(_run_rows)))
        updates = {
            "status": RunStatus.COMPLETED,
            "completed_at": datetime.utcnow(),
            "progress_percent": 100, "progress_stage": "completed", "progress_detail": "Done",
        }
        for key in ("total_messages", "detected_posts", "matched_count", "needs_review_count",
                    "not_in_database_count", "fuzzy_matched_count", "ai_matched_count",
                    "suggested_additions_count", "matched_via_image_count", "image_analyzed_count",
                    "image_enriched_count", "aftermarket_count", "discarded_count"):
            updates[key] = result.get(key, 0)
        for key, field_name in (("matched_csv", "matched_csv_gridfs_id"),
                                ("needs_review_csv", "needs_review_csv_gridfs_id"),
                                ("not_in_database_csv", "not_in_database_csv_gridfs_id"),
                                ("matched_via_image_csv", "matched_via_image_csv_gridfs_id"),
                                ("suggested_additions_csv", "suggested_csv_gridfs_id")):
            if result.get(key):
                updates[field_name] = await _gridfs_put_text(result[key], f"{key}-{run.id}.csv")
        await WtbWtsRun.find_one(WtbWtsRun.id == run.id).update({"$set": updates})
    except Exception as e:
        await WtbWtsRun.find_one(WtbWtsRun.id == run.id).update({"$set": {
            "status": RunStatus.FAILED, "error_message": str(e), "progress_stage": "failed"}})
        raise
    return str(run.id)
