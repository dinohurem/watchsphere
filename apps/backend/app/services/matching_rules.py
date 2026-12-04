"""Matching rules engine (Kenan's spec, Dec 2026).

The AI keeps doing the matching; these admin rules run after it and can confirm, change or
block its result. Order of evaluation:

1. ignore rules (not an offer: create nothing)
2. production years of the watch and forbid rules (-> review)
3. assign and review rules by priority, lower first; the first one that matches decides
4. by_price rules (pick the variant whose median is within the tolerance of the price)
5. price_floor / price_ceiling of the watch (-> review); the 25% check follows in the generator

Text conditions compare normalised text: lower case, and space, dash, dot, slash (and other
punctuation) are one separator, so "5990 1A" = "5990-1A" = "5990/1A" and "15416ce" = "15416CE".
Words match whole tokens: "blue" does not match inside "bluestone".
"""
from __future__ import annotations

import logging
import re
import statistics
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

ACTIONS = ("assign", "forbid", "review", "ignore", "by_price")
DEFAULT_TOLERANCE = 10.0
# A by_price median needs this many active offers (of one dealer each at most).
MIN_MEDIAN_OFFERS = 3
PRODUCTION_RULE_ID = "watch:production-years"
PRICE_LIMIT_RULE_ID = "watch:price-limits"

# Space, dash, dot and slash are one separator ("5990 1A" = "5990-1A" = "5990/1A").
_SEP = re.compile(r"[\s\-./\\_'\"+#]+")
# A phrase never spans these: "SLATE DIAL | ONLY 2026" must not read as "dial only".
_BREAK = re.compile(r"[|,;:()\[\]{}*!?\n\r]+")


def normalize(text: Optional[str]) -> str:
    """' 5990 1a blue ' : padded with spaces, so ' word ' tests a whole token. Hard breaks
    become a NUL token that no phrase contains."""
    t = _BREAK.sub(" \x00 ", (text or "").lower())
    t = _SEP.sub(" ", t).strip()
    return f" {t} " if t else " "


def word_regex(word: str) -> Optional[str]:
    """MongoDB regex that finds ``word`` with any separator between its parts (a pre-filter;
    ``contains`` decides)."""
    parts = [re.escape(p) for p in normalize(word).replace("\x00", " ").split()]
    return r"[\s\-./\\_'\"+#]*".join(parts) if parts else None


def contains(norm_text: str, word: str) -> bool:
    w = normalize(word)
    return w.strip() != "" and w in norm_text


def parse_year(month_year: Optional[str]) -> Optional[int]:
    """Year of the generator's Monat/Jahr field ('09/25', '2024', '2022+', '11-2024')."""
    s = (month_year or "").strip()
    if not s:
        return None
    m = re.search(r"((?:19|20)\d{2})", s)
    if m:
        return int(m.group(1))
    m = re.search(r"/(\d{2})(?:\+|$)", s)
    if m:
        yy = int(m.group(1))
        return 2000 + yy if yy <= 50 else 1900 + yy
    return None


def parse_price(preis: Optional[str]) -> tuple[Optional[float], Optional[str]]:
    """'177,000 HKD' -> (177000.0, 'HKD')."""
    s = (preis or "").strip()
    if not s:
        return None, None
    num, _, cur = s.partition(" ")
    digits = re.sub(r"[^\d.]", "", num.replace(",", ""))
    try:
        value = float(digits) if digits else None
    except ValueError:
        value = None
    return value, (cur.strip().upper() or None)


@dataclass
class RowFacts:
    text: str
    ws_code: Optional[str] = None
    candidates: list[str] = field(default_factory=list)
    year: Optional[int] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    side: Optional[str] = None  # WTS | WTB
    group: Optional[str] = None
    dealer: Optional[str] = None
    country: Optional[str] = None


@dataclass
class Decision:
    action: str  # keep | assign | review | ignore
    ws_code: Optional[str] = None
    rule_id: Optional[str] = None
    reason: str = ""


@dataclass
class RuleSet:
    """Everything one generator run needs, loaded once (rules, watch limits, medians, FX)."""
    rules: list = field(default_factory=list)  # MatchingRule-like objects, active, by priority
    watches: dict = field(default_factory=dict)  # lower ws_code -> dict
    medians: dict = field(default_factory=dict)  # (lower ws_code, year|None) -> USD median
    rates: dict = field(default_factory=dict)

    def watch(self, code: Optional[str]) -> Optional[dict]:
        return self.watches.get((code or "").strip().lower()) if code else None

    def to_usd(self, amount: Optional[float], currency: Optional[str]) -> Optional[float]:
        if amount is None:
            return None
        from app.services import fx

        return fx.convert(amount, currency or "USD", "USD", self.rates)

    def median(self, code: str, year: Optional[int]) -> Optional[float]:
        key = code.strip().lower()
        if year is not None and (key, year) in self.medians:
            return self.medians[(key, year)]
        return self.medians.get((key, None))


def _get(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _codes(rule) -> list[str]:
    return [c for c in (_get(_get(rule, "scope"), "ws_code") or []) if c]


def _subjects(facts: RowFacts) -> list[str]:
    out = []
    for c in [facts.ws_code, *facts.candidates]:
        if c and c.lower() not in {o.lower() for o in out}:
            out.append(c)
    return out


def scope_matches(rule, facts: RowFacts, rs: RuleSet, norm_text: str) -> bool:
    """Every filled scope field must hold for the row's watch (or one of its candidates)."""
    scope = _get(rule, "scope")
    codes = [c.lower() for c in _codes(rule)]
    reference = (_get(scope, "reference") or "").strip()
    brand = (_get(scope, "brand") or "").strip()
    if not codes and not reference and not brand:
        return False
    subjects = _subjects(facts)
    if codes and not any(s.lower() in codes for s in subjects):
        return False
    if reference:
        ref = normalize(reference).strip()
        by_watch = any(
            normalize(s).strip().startswith(ref)
            or normalize((rs.watch(s) or {}).get("reference")).strip().startswith(ref)
            for s in subjects
        )
        if not by_watch and not contains(norm_text, reference):
            return False
    if brand and brand != "*":
        if not any(((rs.watch(s) or {}).get("brand") or "").lower() == brand.lower() for s in subjects):
            return False
    return True


def _digits(s: Optional[str]) -> str:
    return re.sub(r"\D", "", s or "")


def when_matches(rule, facts: RowFacts, rs: RuleSet, norm_text: str) -> bool:
    when = _get(rule, "when")
    if when is None:
        return True
    any_words = _get(when, "text_any") or []
    if any_words and not any(contains(norm_text, w) for w in any_words):
        return False
    if not all(contains(norm_text, w) for w in (_get(when, "text_all") or [])):
        return False
    if any(contains(norm_text, w) for w in (_get(when, "text_none") or [])):
        return False
    y_min, y_max = _get(when, "year_min"), _get(when, "year_max")
    if y_min is not None or y_max is not None:
        if facts.year is None:
            return False
        if y_min is not None and facts.year < y_min:
            return False
        if y_max is not None and facts.year > y_max:
            return False
    p_min, p_max = _get(when, "price_min"), _get(when, "price_max")
    if p_min is not None or p_max is not None:
        from app.services import fx

        value = (fx.convert(facts.price, facts.currency or "USD", _get(when, "currency") or "USD", rs.rates)
                 if facts.price is not None else None)
        if value is None:
            return False
        if p_min is not None and value < p_min:
            return False
        if p_max is not None and value > p_max:
            return False
    side = (_get(when, "side") or "").upper()
    if side and side != (facts.side or "").upper():
        return False
    group = (_get(when, "group") or "").strip().lower()
    if group and group not in (facts.group or "").lower():
        return False
    dealer = _digits(_get(when, "dealer_number"))
    if dealer:
        got = _digits(facts.dealer)
        if not got or not (got.endswith(dealer) or dealer.endswith(got)):
            return False
    country = (_get(when, "dealer_country") or "").strip().lower()
    if country and country != (facts.country or "").strip().lower():
        return False
    return True


def _action(rule) -> str:
    return (_get(_get(rule, "then"), "action") or "").lower()


def _rid(rule) -> str:
    return _get(rule, "rule_id") or _get(rule, "id") or ""


def _limit_decision(code: Optional[str], facts: RowFacts, rs: RuleSet) -> Optional[Decision]:
    """Production years and USD floor / ceiling of the watch the row ends up on."""
    w = rs.watch(code)
    if not w:
        return None
    if facts.year is not None:
        start, end = w.get("produced_from"), w.get("produced_until")
        if start and facts.year < start:
            return Decision("review", code, PRODUCTION_RULE_ID,
                            f"Year {facts.year} before production of {w['ws_code']} (from {start})")
        if end and facts.year > end:
            return Decision("review", code, PRODUCTION_RULE_ID,
                            f"Year {facts.year} after production of {w['ws_code']} (until {end})")
    return None


def _price_limit_decision(code: Optional[str], facts: RowFacts, rs: RuleSet) -> Optional[Decision]:
    w = rs.watch(code)
    if not w:
        return None
    usd = rs.to_usd(facts.price, facts.currency)
    if usd is None:
        return None
    floor, ceiling = w.get("price_floor"), w.get("price_ceiling")
    if floor and usd < floor:
        return Decision("review", code, PRICE_LIMIT_RULE_ID,
                        f"Price {usd:,.0f} USD below floor {floor:,.0f} USD of {w['ws_code']}")
    if ceiling and usd > ceiling:
        return Decision("review", code, PRICE_LIMIT_RULE_ID,
                        f"Price {usd:,.0f} USD above ceiling {ceiling:,.0f} USD of {w['ws_code']}")
    return None


def _by_price(rule, facts: RowFacts, rs: RuleSet) -> Decision:
    rid = _rid(rule)
    tolerance = _get(_get(rule, "then"), "tolerance")
    tolerance = float(tolerance) if tolerance not in (None, "") else DEFAULT_TOLERANCE
    usd = rs.to_usd(facts.price, facts.currency)
    if usd is None:
        return Decision("review", facts.ws_code, rid, "No price to decide the variant by")
    hits = []
    for code in _codes(rule):
        med = rs.median(code, facts.year)
        if med and abs(usd - med) / med * 100 <= tolerance:
            hits.append(code)
    if len(hits) == 1:
        w = rs.watch(hits[0])
        return Decision("assign", (w or {}).get("ws_code") or hits[0], rid,
                        f"Price {usd:,.0f} USD within {tolerance:g}% of the median of {hits[0]}")
    if not hits:
        return Decision("review", facts.ws_code, rid, f"Price {usd:,.0f} USD near no variant's median")
    return Decision("review", facts.ws_code, rid, f"Price fits several variants: {', '.join(hits)}")


def evaluate(facts: RowFacts, rs: RuleSet) -> Decision:
    """The decision for one row (see the module docstring for the order)."""
    norm_text = normalize(facts.text)
    rules = rs.rules

    def firing(action_names: Iterable[str]):
        for rule in rules:
            if _action(rule) in action_names and scope_matches(rule, facts, rs, norm_text) \
                    and when_matches(rule, facts, rs, norm_text):
                yield rule

    # 1. ignore
    for rule in firing(("ignore",)):
        return Decision("ignore", None, _rid(rule), "Not an offer")

    # 2. production years of the current watch, then forbidden matches
    limit = _limit_decision(facts.ws_code, facts, rs)
    if limit:
        return limit
    for rule in firing(("forbid",)):
        if facts.ws_code and facts.ws_code.lower() in [c.lower() for c in _codes(rule)]:
            return Decision("review", facts.ws_code, _rid(rule), f"{facts.ws_code} is forbidden for this line")
        # A forbidden candidate is no longer one.
        facts.candidates = [c for c in facts.candidates
                            if c.lower() not in [x.lower() for x in _codes(rule)]]

    decided: Optional[Decision] = None
    # 3. assign / review by priority, first match wins
    for rule in firing(("assign", "review")):
        if _action(rule) == "review":
            return Decision("review", facts.ws_code, _rid(rule), "Rule sends this line to review")
        target = _get(_get(rule, "then"), "ws_code")
        w = rs.watch(target)
        decided = Decision("assign", (w or {}).get("ws_code") or target, _rid(rule), "Assigned by rule")
        break

    # 4. by_price
    if decided is None:
        for rule in firing(("by_price",)):
            decided = _by_price(rule, facts, rs)
            if decided.action == "review":
                return decided
            break

    final_code = decided.ws_code if decided else facts.ws_code
    if decided is not None:
        limit = _limit_decision(final_code, facts, rs)
        if limit:
            return limit
    # 5. hard price limits of the watch
    limit = _price_limit_decision(final_code, facts, rs)
    if limit:
        return limit
    return decided or Decision("keep", facts.ws_code)


# ---------------------------------------------------------------- loading ---- #

async def load_ruleset(extra_codes: Iterable[str] = ()) -> RuleSet:
    """Active rules, the catalogue limits and the medians the by_price rules need."""
    from app.models.matching_rule import MatchingRule
    from app.models.order import Order
    from app.models.watch import Watch
    from app.services import fx

    rules = await MatchingRule.find(MatchingRule.active == True).sort("+priority").to_list()  # noqa: E712
    try:
        rates = await fx.load_rates()
    except Exception:  # noqa: BLE001
        rates = dict(fx.SEED_RATES)
    coll = Watch.get_motor_collection()
    watches = {}
    async for w in coll.find({}, {"ws_code": 1, "brand": 1, "reference": 1, "status": 1,
                                  "produced_from": 1, "produced_until": 1,
                                  "price_floor": 1, "price_ceiling": 1}):
        code = (w.get("ws_code") or "").strip()
        if code:
            watches[code.lower()] = {**w, "ws_code": code}

    price_codes = {c for r in rules if _action(r) == "by_price" for c in _codes(r)}
    medians: dict = {}
    if price_codes:
        stored = {}
        for c in price_codes:
            w = watches.get(c.lower())
            stored[c.lower()] = (w or {}).get("ws_code") or c
        rows = await Order.get_motor_collection().find(
            {"ws_code": {"$in": list(stored.values())}, "status": "active", "order_type": "sell",
             "usd_price": {"$gt": 0}},
            {"ws_code": 1, "usd_price": 1, "year": 1, "whatsapp_phone": 1},
        ).to_list(length=None)
        by_key: dict = {}
        for o in rows:
            key = (o["ws_code"] or "").lower()
            dealer = o.get("whatsapp_phone") or str(o["_id"])
            by_key.setdefault((key, None), {}).setdefault(dealer, []).append(o["usd_price"])
            if o.get("year"):
                by_key.setdefault((key, o["year"]), {}).setdefault(dealer, []).append(o["usd_price"])
        for k, dealers in by_key.items():
            values = [statistics.median(v) for v in dealers.values()]  # one value per dealer
            if len(values) >= MIN_MEDIAN_OFFERS:
                medians[k] = statistics.median(values)
    return RuleSet(rules=list(rules), watches=watches, medians=medians, rates=rates)


async def record_hits(counts: dict[str, int]) -> None:
    """Add one run's decisions to the per-day counters."""
    from app.models.matching_rule import MatchingRuleHit

    if not counts:
        return
    day = datetime.utcnow().strftime("%Y-%m-%d")
    coll = MatchingRuleHit.get_motor_collection()
    for rid, n in counts.items():
        try:
            await coll.update_one({"rule_id": rid, "day": day}, {"$inc": {"hits": n}}, upsert=True)
        except Exception as exc:  # counters never fail a run
            logger.warning("matching rules: hit counter for %s not saved: %s", rid, exc)


# --------------------------------------------------------- generator rows ---- #

def facts_from_row(row: dict, mode: Optional[str] = None) -> RowFacts:
    price, currency = parse_price(row.get("Preis"))
    return RowFacts(
        text=row.get("_original_content") or row.get("Original Text") or "",
        ws_code=(row.get("WS-Code") or "").strip() or None,
        candidates=[c.get("ws_code") for c in (row.get("_candidates") or []) if c.get("ws_code")],
        year=parse_year(row.get("Monat/Jahr")),
        price=price,
        currency=currency,
        side=row.get("Nachrichten Art") or mode,
        group=row.get("_group") or row.get("Gruppe"),
        dealer=row.get("_sender_phone") or row.get("Nummer"),
        country=row.get("Standort"),
    )


def _add_reason(row: dict, reason: str) -> None:
    row["Review Reason"] = reason if not row.get("Review Reason") else f"{row['Review Reason']}; {reason}"
    row["_review_reason"] = row["Review Reason"]


def apply_to_buckets(
    rs: RuleSet,
    mode: str,
    matched: list[dict],
    needs_review: list[dict],
    discarded: list[dict],
    *,
    include_review: bool = True,
) -> dict[str, int]:
    """Apply the rules to a run's rows in place; returns {rule_id: decisions}."""
    counts: dict[str, int] = {}
    if not rs.rules and not any(
        w.get("produced_from") or w.get("produced_until") or w.get("price_floor") or w.get("price_ceiling")
        for w in rs.watches.values()
    ):
        return counts
    to_review: list[int] = []
    to_discard_m: list[int] = []
    for i, row in enumerate(matched):
        d = evaluate(facts_from_row(row, mode), rs)
        if d.action == "keep":
            continue
        counts[d.rule_id] = counts.get(d.rule_id, 0) + 1
        row["_rule_id"] = d.rule_id
        if d.action == "assign":
            _assign(row, d, rs)
        elif d.action == "review":
            row["_rule_review"] = True
            _add_reason(row, f"Rule {d.rule_id}: {d.reason}")
            to_review.append(i)
        elif d.action == "ignore":
            row["_discard_reason"] = f"Rule {d.rule_id}: {d.reason}"
            to_discard_m.append(i)
    moved_to_matched: list[int] = []
    to_discard_r: list[int] = []
    if include_review:
        for i, row in enumerate(needs_review):
            d = evaluate(facts_from_row(row, mode), rs)
            if d.action == "keep":
                continue
            counts[d.rule_id] = counts.get(d.rule_id, 0) + 1
            row["_rule_id"] = d.rule_id
            if d.action == "assign":
                _assign(row, d, rs)
                row.pop("Review Reason", None)
                row.pop("_review_reason", None)
                moved_to_matched.append(i)
            elif d.action == "review":
                row["_rule_review"] = True
                _add_reason(row, f"Rule {d.rule_id}: {d.reason}")
            elif d.action == "ignore":
                row["_discard_reason"] = f"Rule {d.rule_id}: {d.reason}"
                to_discard_r.append(i)
    for i in sorted(set(to_review) | set(to_discard_m), reverse=True):
        row = matched.pop(i)
        (discarded if i in to_discard_m else needs_review).append(row)
    for i in sorted(set(moved_to_matched) | set(to_discard_r), reverse=True):
        row = needs_review.pop(i)
        (discarded if i in to_discard_r else matched).append(row)
    return counts


def _assign(row: dict, d: Decision, rs: RuleSet) -> None:
    w = rs.watch(d.ws_code) or {}
    row["WS-Code"] = w.get("ws_code") or d.ws_code
    if w.get("brand"):
        row["Marke"] = w["brand"]
