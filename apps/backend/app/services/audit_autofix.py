"""Correct the offers the daily parser audit flagged, when the audit and the current parser agree.

A parser fix only helps the next reading of a line. An offer whose new reading is not imported (it waits for
review, or a price check holds it back) keeps the wrong value of the old parser and is flagged every day
(RM055 White Ceramic, RM011 White Demon, Dec 2026). After each audit this job reads the flagged offers again
with the current parser (the matching step only: no AI call, no cost) and corrects one when ALL of this holds:

- the parser finds exactly one reading for the offer's WS code in the stored text, and it differs;
- only what the audit flagged changes (date, price or condition). The stored text can lack the headers of the
  message ("USED:", "prices in HKD"), so an unflagged difference proves nothing and skips the offer. Exception: a
  price that is not written on the offer's own lines while the new one is; the old reading was another watch's;
- the audit, which reads the raw line with its own rules, finds nothing wrong with the corrected offer;
- no person decided the value: price approved, offer edited by hand, date read from the photo.

A corrected price goes through the same check as an import (price_flags): an outlier is held for approval.
``PARSER_AUDIT_AUTOFIX_MODE``: ``off``, ``dry_run`` (proposals in the audit email and report, nothing is
written; default) or ``apply``. The values before the change are kept in the audit report.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, Optional

from app.services import parser_audit as pa
from app.services.parser_rev import PARSER_REV

logger = logging.getLogger(__name__)

MODES = ("off", "dry_run", "apply")
DATE_CODES = {"YEAR_NOT_IN_LINE", "YEAR_MISSING", "YEAR_FROM_NEIGHBOR_LINE", "MONTH_NOT_IN_LINE",
              "MONTH_FROM_NEIGHBOR_LINE"}
PRICE_CODES = {"PRICE_FROM_NEIGHBOR_LINE", "PRICE_MAGNITUDE", "CURRENCY_MISMATCH", "DISCOUNT_WITHOUT_PERCENT",
               "DISCOUNT_FROM_LINKS"}
CONDITION_CODES = {"CONDITION_INVALID", "CONDITION_CONTRADICTS_LINE"}
FIXABLE = DATE_CODES | PRICE_CODES | CONDITION_CODES
_PRICE_FLAG = "PRICE FLAG"

SKIP_REASONS = {
    "same_reading": "the current parser reads the same value (audit false alarm, or a parser bug still open)",
    "not_read": "the current parser does not find this watch in the text with certainty",
    "ambiguous": "the text has several different readings for this watch",
    "other_fields_differ": "a value the audit did not flag would change too",
    "audit_disagrees": "the audit still finds a problem in the new reading",
    "price_approved": "an admin approved this price",
    "edited_by_hand": "edited by hand",
    "date_from_photo": "the date was read from the photo",
    "no_price": "the current parser reads no plausible price",
    "changed_meanwhile": "the offer changed during the run",
    "error": "failed",
}


def mode() -> str:
    from app.core.config import settings

    value = (settings.PARSER_AUDIT_AUTOFIX_MODE or "off").strip().lower()
    return value if value in MODES else "off"


def _val(v: Any) -> Any:
    return getattr(v, "value", v)


def _code(v: Any) -> str:
    return str(v or "").strip().upper()


def read_again(order: dict, watch_index: dict, rates: Optional[dict] = None) -> list[dict]:
    """The current parser's certain readings of the offer's WS code in its stored text, each once."""
    from app.api.v1.endpoints.whatsapp import parse_csv_price, parse_month_year
    from app.services import wtb_wts_service as g

    posted = order.get("created_at") or datetime.utcnow()
    message = {"timestamp": posted, "sender": order.get("whatsapp_phone") or "",
               "content": order.get("source_text") or "", "attachments": []}
    buckets = g._process_messages_sync([message], "WTS", watch_index, order.get("source_group") or "",
                                       posted.month, posted.year, None, rates)
    out: list[dict] = []
    for row in buckets["matched_rows"]:
        if _code(row.get("WS-Code")) != _code(order.get("ws_code")):
            continue
        price, currency = parse_csv_price(row.get("Preis") or "")
        year, month, raw = parse_month_year((row.get("Monat/Jahr") or "").strip())
        condition = row.get("Zustand") or None
        reading = {"price": price, "currency": currency, "year": year, "watch_month": month, "year_raw": raw,
                   "condition": condition if condition in ("Unworn", "Used") else None}
        if reading not in out:
            out.append(reading)
    return out


def _own_text(order: dict) -> str:
    text = order.get("source_text") or ""
    own = pa._own_text(order, text, pa.split_lines(text))
    return own[0] if own else ""


def plan(order: dict, codes: set[str], readings: list[dict]) -> tuple[Optional[dict], str]:
    """Pure. (fields to set, "") or (None, skip reason) for one flagged offer."""
    from app.services import wtb_wts_service as g

    if not readings:
        return None, "not_read"
    if len(readings) > 1:
        return None, "ambiguous"
    new = readings[0]
    date_keys = ("year", "watch_month", "year_raw")
    date_differs = any((new[k] or None) != (order.get(k) or None) for k in date_keys)
    amount_differs = abs((new["price"] or 0) - (order.get("price") or 0)) >= 0.5
    price_differs = amount_differs or (new["currency"] or "").upper() != (order.get("currency") or "").upper()
    condition_differs = new["condition"] != (_val(order.get("condition")) or None)

    # the stored amount is not on the offer's own lines, the new one is: it was another watch's
    own = _own_text(order)
    other_watch = bool(amount_differs and new["price"] and own and pa.price_in_line(new["price"], own)
                       and not pa.price_in_line(order.get("price") or 0, own))
    sets: dict[str, Any] = {}
    if date_differs and codes & DATE_CODES:
        sets.update({k: new[k] for k in date_keys})
    if price_differs and (codes & PRICE_CODES or other_watch):
        sets.update(price=new["price"], currency=new["currency"])
    if condition_differs and (codes & CONDITION_CODES or other_watch):
        sets["condition"] = new["condition"]
    if not sets:
        return None, "same_reading"
    if (date_differs and "year" not in sets) or (price_differs and "price" not in sets):
        return None, "other_fields_differ"
    if order.get("hand_edited_at"):
        return None, "edited_by_hand"
    if "year" in sets and order.get("date_from_photo"):
        return None, "date_from_photo"
    if "price" in sets:
        if order.get("price_approved"):
            return None, "price_approved"
        if not new["price"] or not g.validate_price(str(int(new["price"])), order.get("brand"))[0]:
            return None, "no_price"
        remarks = order.get("remarks") or ""
        if _PRICE_FLAG in remarks:  # it judged the old amount
            sets["remarks"] = remarks.split(_PRICE_FLAG, 1)[0].rstrip(" |") or None

    before = {f["code"] for f in pa.audit_order(order)}
    after = {f["code"] for f in pa.audit_order({**order, **sets})}
    if after - pa.LOW_PRIORITY or after - before:
        return None, "audit_disagrees"
    return sets, ""


async def _price_check(doc: dict, sets: dict, rates: dict) -> dict:
    """USD price and, for an outlier, the hold: what an import of the new price would store."""
    from app.models.order import Order
    from app.services import fx, price_flags

    usd = fx.convert(sets["price"], sets["currency"], "USD", rates)
    extra: dict[str, Any] = {"usd_price": round(usd, 2) if usd is not None else None}
    order = Order.model_validate({**doc, **sets, **extra, "id": doc["_id"]})
    await price_flags.recheck_held(order, rates)
    return {**extra, "status": _val(order.status), "price_flag": order.price_flag}


async def run(findings: list[dict], how: Optional[str] = None) -> dict[str, Any]:
    """Go over the audit's findings. Returns the summary for the email and the report."""
    from bson import ObjectId

    from app.core.config import settings
    from app.models.order import Order, OrderStatus
    from app.services import fx, remark_rules
    from app.services import wtb_wts_service as g

    how = how or mode()
    by_offer: dict[str, set[str]] = {}
    for f in findings:
        if f["code"] in FIXABLE and _val(f.get("side")) == "sell":
            by_offer.setdefault(f["order_id"], set()).add(f["code"])
    result: dict[str, Any] = {"mode": how, "flagged": len(by_offer), "changes": [], "skipped": {}, "written": 0,
                              "too_many": False}
    if how == "off" or not by_offer:
        return result

    def skip(reason: str) -> None:
        result["skipped"][reason] = result["skipped"].get(reason, 0) + 1

    col = Order.get_motor_collection()
    query = {"_id": {"$in": [ObjectId(i) for i in by_offer]}, "status": OrderStatus.ACTIVE.value,
             "superseded_by": None}
    docs = [d async for d in col.find(query)]
    for _ in range(len(by_offer) - len(docs)):
        skip("changed_meanwhile")
    rates = await fx.load_rates()
    index = await g.cached_watch_index()
    g._ACTIVE_REMARK_CONFIG = await remark_rules.load_remark_config()

    pending: list[tuple[dict, dict, dict]] = []
    for doc in docs:
        try:
            codes = by_offer[str(doc["_id"])]
            readings = await asyncio.to_thread(read_again, doc, index, rates)
            sets, reason = plan(doc, codes, readings)
            if sets is None:
                skip(reason)
                continue
            shown = [k for k in ("price", "currency", "year", "watch_month", "year_raw", "condition", "remarks")
                     if k in sets and (sets[k] or None) != (_val(doc.get(k)) or None)]
            if "price" in sets:
                sets.update(await _price_check(doc, sets, rates))
        except Exception as exc:  # one odd offer never stops the run
            logger.warning("audit autofix: %s failed: %s", doc.get("_id"), str(exc)[:200])
            skip("error")
            continue
        # everything overwritten, so a change can be undone from the report
        change = {"order_id": str(doc["_id"]), "ws_code": doc.get("ws_code"), "dealer": doc.get("whatsapp_phone"),
                  "codes": sorted(codes), "fields": shown,
                  "before": {k: _val(doc.get(k)) for k in sets}, "after": dict(sets),
                  "held": sets.get("status") == OrderStatus.HELD.value}
        pending.append((doc, sets, change))

    if how == "apply" and len(pending) > settings.PARSER_AUDIT_AUTOFIX_MAX:
        # that many at once is a parser or audit bug, not leftovers: a person looks first
        logger.warning("audit autofix: %d corrections, more than %d: nothing written", len(pending),
                       settings.PARSER_AUDIT_AUTOFIX_MAX)
        result["too_many"] = True
    write = how == "apply" and not result["too_many"]
    stats: set[str] = set()
    for doc, sets, change in pending:
        if write:
            # only when nobody touched the offer since it was read (an import runs in parallel)
            unchanged = {k: doc.get(k) for k in ("_id", "status", "price", "currency", "year", "watch_month",
                                                 "condition", "source_text", "updated_at", "hand_edited_at")}
            fields = {**sets, "parser_rev": PARSER_REV, "updated_at": datetime.utcnow()}
            if "condition" in sets:
                fields["condition_raw"] = None
                change["before"]["condition_raw"] = doc.get("condition_raw")
            res = await col.update_one(unchanged, {"$set": fields})
            if not res.modified_count:
                skip("changed_meanwhile")
                continue
            result["written"] += 1
            stats.add(doc["ws_code"])
        result["changes"].append(change)
    if stats:
        from app.services.market_stats import recompute_for_safe

        await recompute_for_safe(sorted(stats))
    logger.info("audit autofix (%s): %d flagged, %d to correct, %d written, skipped %s", how, len(by_offer),
                len(pending), result["written"], result["skipped"])
    return result


def _reading_text(values: dict, fields: list[str]) -> str:
    parts = []
    if "price" in fields or "currency" in fields:
        parts.append(f"{values.get('price') or 0:,.0f} {values.get('currency') or ''}".strip())
    if {"year", "watch_month", "year_raw"} & set(fields):
        year, month = values.get("year"), values.get("watch_month")
        date = f"{month:02d}/{year}" if year and month else str(values.get("year_raw") or year or "")
        parts.append(date or "no date")
    if "condition" in fields:
        parts.append(values.get("condition") or "no condition")
    return ", ".join(parts)


def email_lines(result: Optional[dict[str, Any]], limit: int = 25) -> list[str]:
    if not result or result["mode"] == "off" or not result["flagged"]:
        return []
    if result.get("error"):
        return [f"Automatic correction failed, nothing was changed: {result['error']}"]
    n, applied = len(result["changes"]), result["mode"] == "apply" and not result["too_many"]
    if applied:
        head = f"Automatic correction: {n} of {result['flagged']} flagged offer(s) corrected."
    else:
        head = (f"Automatic correction (dry run, nothing was changed): {n} of {result['flagged']} flagged "
                "offer(s) would be corrected.")
    if result["too_many"]:
        head = (f"Automatic correction STOPPED: {n} corrections at once is more than the limit, nothing was "
                "changed. Please check the list first.")
    lines = [head]
    for c in result["changes"][:limit]:
        held = " (price goes to the Approval page)" if c["held"] else ""
        lines.append(f"    {c['ws_code']} | {c['dealer']} | {_reading_text(c['before'], c['fields'])} → "
                     f"{_reading_text(c['after'], c['fields'])}{held}")
    if n > limit:
        lines.append(f"    … and {n - limit} more in the full report")
    for reason, count in sorted(result["skipped"].items(), key=lambda kv: -kv[1]):
        lines.append(f"    left alone: {count} – {SKIP_REASONS.get(reason, reason)}")
    return lines
