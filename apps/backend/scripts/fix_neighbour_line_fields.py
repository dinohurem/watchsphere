"""Correct stored offers whose year / month / price came from a NEIGHBOURING line of the dealer's message.

Before the fix of Dec 2026 the generator glued lines of other watches (unknown reference, section header,
decoration) in front of a matched line and read the first year there:
    "New 140.032 22y full set HKD:640000 / PP Stock / Used 5711/1R-001 18y full set HKD:1520000"
was stored as 5711/1R-001, year 2022. This script reads every active imported sell offer's OWN line again
(``app.services.offer_reread``: the line that names the watch and carries the stored price) with the current
generator rules, and corrects:

  * year / month   the own line says another date -> the own line's date; the own line says none but the
                   stored date is written on another line of the text -> cleared
  * price          the stored price is not on the own line but on another line -> the own line's price
                   (same currency only)
  * source_text    shortened to the own line, so the repost identity (``line_key``) matches the new parser

Condition and remarks are only COUNTED (``condition_neighbour``), never changed here.
An offer whose corrected values already exist as another active offer of the same dealer and watch is not
touched (``duplicate_exists``): it is a phantom copy to review by hand. Nothing is ever deleted.

Dry run by default. ``--apply`` first writes a JSON backup (old values of every offer it changes), then
updates, then recomputes the market stats of the touched watches.

Usage (from apps/backend, production variables through Railway):
    railway run --service watchsphere-backend python scripts/fix_neighbour_line_fields.py [--limit N]
    railway run --service watchsphere-backend python scripts/fix_neighbour_line_fields.py --apply \\
        --backup /path/to/backup.json
Env: MONGODB_URL, MONGODB_DB_NAME (default "watchsphere").
"""
import argparse
import asyncio
import json
import os
import re
import sys
from datetime import datetime
from typing import Any, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SAMPLE_SIZE = int(os.environ.get("FIX_SAMPLE_SIZE", "30"))
BATCH = 500


def _my_tuple(month_year: str) -> tuple:
    from app.api.v1.endpoints.whatsapp import parse_month_year

    y, m, raw = parse_month_year((month_year or "").strip())
    return (y or None, m or None, raw or None)


def replay(doc: dict, watch_index: dict) -> list[dict]:
    """The stored text through the CURRENT generator (as a message of its sender, at the offer's date);
    the rows it gives for the offer's watch."""
    from app.services import wtb_wts_service as g

    created = doc.get("first_seen_at") or doc.get("created_at")
    created = created if isinstance(created, datetime) else datetime.utcnow()
    msg = {"content": doc["source_text"], "sender": doc.get("whatsapp_phone") or "", "timestamp": created,
           "attachments": []}
    res = g._process_messages_sync([msg], "WTS", watch_index, doc.get("source_group") or "G", created.month,
                                   created.year, None, None)
    code = str(doc.get("ws_code") or "").strip().upper()
    rows = []
    for key in ("matched_rows", "needs_review_rows", "not_in_database_rows", "aftermarket_rows"):
        rows += [r for r in res[key] if str(r.get("WS-Code") or "").strip().upper() == code]
    return rows


def analyze(doc: dict, watch_index: dict, rates: Optional[dict] = None) -> dict:
    """Pure. ``{"skip": reason}`` or ``{"changes": [...], "set": {...}, "old": {...}, "new": {...}}``.

    Only a stored value that is written on ANOTHER line of the text than the offer's own listing (what
    the fixed generator reads) is corrected; a difference that is only a parser-version difference is
    counted as ``other_difference`` and left alone."""
    from app.api.v1.endpoints.whatsapp import parse_csv_price
    from app.services import wtb_wts_service as g

    if str(getattr(doc.get("order_type"), "value", doc.get("order_type")) or "").lower() != "sell":
        return {"skip": "not_sell"}
    text = (doc.get("source_text") or "").strip()
    if len([l for l in text.split("\n") if l.strip()]) < 2:
        return {"skip": "single_line"}
    rows = replay(doc, watch_index)
    if not rows:
        return {"skip": "no_row_for_watch"}
    stored_price = doc.get("price") or 0
    if len(rows) > 1:
        same = [r for r in rows if abs((parse_csv_price(r.get("Preis") or "")[0] or 0) - stored_price) < 0.5]
        if len(same) != 1:
            # the stored price is not any row's own price: take the only row of the text that has a price
            # the stored one is not, only when it is unambiguous
            return {"skip": "several_rows_for_watch"}
        rows = same
    row = rows[0]
    scope = (row.get("Original Text") or "").strip()
    anchors = [re.sub(r"[^a-z0-9]", "", str(a).lower()) for a in
               [doc.get("ws_code"), doc.get("reference"), *(doc.get("aliases") or []), *(doc.get("oem_references") or [])]
               if a]
    if not any(len(a) >= 3 and a in re.sub(r"[^a-z0-9]", "", scope.lower()) for a in anchors):
        return {"skip": "row_does_not_name_the_watch"}
    if not scope or scope == text:
        return {"skip": "own_listing_is_whole_text"}
    created = doc.get("first_seen_at") or doc.get("created_at")
    created = created if isinstance(created, datetime) else datetime.utcnow()
    phone = doc.get("whatsapp_phone")
    country = g.get_country_from_phone(phone) if phone else None
    others = [l.strip() for l in text.split("\n") if l.strip() and l.strip() not in scope]

    old = {"year": doc.get("year"), "watch_month": doc.get("watch_month"), "year_raw": doc.get("year_raw"),
           "price": doc.get("price"), "usd_price": doc.get("usd_price"), "currency": doc.get("currency"),
           "condition": getattr(doc.get("condition"), "value", doc.get("condition")),
           "source_text": doc.get("source_text")}
    sets: dict[str, Any] = {}
    changes: list[str] = []
    other_difference = False

    # --- year / month
    stored_key = (doc.get("year") or None, doc.get("watch_month") or None, doc.get("year_raw") or None)
    own_key = _my_tuple(row.get("Monat/Jahr") or "")
    if own_key != stored_key:
        on_other_line = stored_key != (None, None, None) and any(
            _my_tuple(g._resolve_month_year(o, "WTS", created.month, created.year)[1]) == stored_key
            for o in others)
        if on_other_line:
            sets.update({"year": own_key[0], "watch_month": own_key[1], "year_raw": own_key[2]})
            if own_key[0] != stored_key[0]:
                changes.append("year" if own_key[0] else "year_cleared")
            else:
                changes.append("month")
        else:
            other_difference = True

    # --- price: the stored price is on another line, the own listing has a different one
    price, currency = parse_csv_price(row.get("Preis") or "")
    if price and (currency or "").upper() == (doc.get("currency") or "").upper() \
            and abs(price - stored_price) >= 0.5:
        stored_int = int(round(stored_price))
        own_values = g._price_values_in_text(scope)
        if stored_int not in own_values and any(stored_int in g._price_values_in_text(o) for o in others):
            from app.services import fx as fx_service

            rates = rates or fx_service.cached_rates()
            usd = fx_service.convert(price, currency, "USD", rates)
            sets.update({"price": price, "usd_price": round(usd, 2) if usd is not None else None})
            changes.append("price")
        else:
            other_difference = True

    # --- condition: counted only
    own_cond = row.get("Zustand") or None
    cond_neighbour = False
    if own_cond != old["condition"] and old["condition"]:
        for o in others:
            if (g.extract_condition_from_line(o, None, "WTS", created.year) or None) == old["condition"]:
                cond_neighbour = True
                break

    if changes:
        sets["source_text"] = scope
    new = {**old, **sets}
    return {"changes": changes, "set": sets, "old": old, "new": new, "own_line": scope,
            "condition_neighbour": cond_neighbour, "other_difference": other_difference}


def _label(d: dict) -> str:
    y, m = d.get("year"), d.get("watch_month")
    return f"{m:02d}/{y}" if y and m else (str(y) if y else (d.get("year_raw") or "-"))


async def _build_watch_index(db) -> dict:
    """The catalogue index from the watches collection (read only)."""
    from app.services import wtb_wts_service as g

    lines = []
    async for w in db["watches"].find({}, {"ws_code": 1, "brand": 1, "model": 1, "reference": 1, "oem_references": 1,
                                          "aliases": 1, "dial": 1, "bracelet": 1, "status": 1, "list_prices": 1}):
        lines.append(json.dumps({
            "ws_code": w.get("ws_code") or "", "brand": w.get("brand") or "", "model": w.get("model") or "",
            "reference": w.get("reference") or "", "oem_references": w.get("oem_references") or [],
            "aliases": w.get("aliases") or [], "dial": w.get("dial") or "", "bracelet": w.get("bracelet") or "",
            "list_prices": w.get("list_prices") or {}, "status": str(getattr(w.get("status"), "value", w.get("status")) or "active")},
            default=str))
    return await g.build_watch_index("\n".join(lines))


async def run(apply: bool, backup: Optional[str], limit: Optional[int]) -> dict:
    from motor.motor_asyncio import AsyncIOMotorClient
    from pymongo import UpdateOne

    from app.services import fx as fx_service
    from app.services import wtb_wts_service as g

    url = os.environ.get("MONGODB_URL")
    if not url:
        raise SystemExit("MONGODB_URL is not set")
    client = AsyncIOMotorClient(url)
    db = client[os.environ.get("MONGODB_DB_NAME") or "watchsphere"]
    col = db["orders"]
    try:
        rates = await fx_service.load_rates()
    except Exception:
        rates = dict(fx_service.SEED_RATES)

    watch_index = await _build_watch_index(db)
    query = {"status": "active", "whatsapp_phone": {"$nin": [None, ""]}, "order_type": "sell",
             "superseded_by": None, "source_text": {"$regex": "\n"}}
    fields = {k: 1 for k in ("ws_code", "reference", "brand", "aliases", "oem_references", "order_type",
                             "whatsapp_phone", "source_text", "source_group", "created_at", "price", "usd_price",
                             "currency", "condition", "condition_raw", "year", "watch_month", "year_raw",
                             "remarks", "notes", "first_seen_at")}
    counts = {"scanned": 0, "changed_offers": 0, "year": 0, "month": 0, "year_cleared": 0, "price": 0,
              "condition_neighbour": 0, "other_difference": 0, "duplicate_exists": 0}
    skipped: dict[str, int] = {}
    samples: list[dict] = []
    updates: list[tuple[Any, dict, dict]] = []   # (id, set, old)
    by_code: set[str] = set()

    async def process(chunk: list[dict]) -> None:
        for doc in chunk:
            counts["scanned"] += 1
            try:
                res = analyze(doc, watch_index, rates)
            except Exception:
                skipped["error"] = skipped.get("error", 0) + 1
                continue
            if "skip" in res:
                skipped[res["skip"]] = skipped.get(res["skip"], 0) + 1
                continue
            counts["condition_neighbour"] += res["condition_neighbour"]
            counts["other_difference"] += res["other_difference"]
            if not res["changes"]:
                continue
            new = res["new"]
            dup = await col.find_one({
                "_id": {"$ne": doc["_id"]}, "status": "active", "ws_code": doc.get("ws_code"),
                "whatsapp_phone": doc.get("whatsapp_phone"), "price": new.get("price"),
                "year": new.get("year"), "watch_month": new.get("watch_month")}, {"_id": 1})
            if dup:
                counts["duplicate_exists"] += 1
                continue
            counts["changed_offers"] += 1
            for c in res["changes"]:
                counts[c] += 1
            by_code.add(doc.get("ws_code") or "")
            updates.append((doc["_id"], res["set"], {k: doc.get(k) for k in res["set"]}))
            if len(samples) < SAMPLE_SIZE:
                samples.append({"id": str(doc["_id"]), "ws_code": doc.get("ws_code"), "changes": res["changes"],
                                "own_line": res["own_line"][:140], "stored_text": res["old"]["source_text"][:400],
                                "before": {"date": _label(res["old"]), "price": res["old"]["price"]},
                                "after": {"date": _label(new), "price": new["price"]}})

    chunk: list[dict] = []
    n = 0
    async for d in col.find(query, fields):
        if limit is not None and n >= limit:
            break
        n += 1
        chunk.append(d)
        if len(chunk) >= BATCH:
            await process(chunk)
            chunk = []
    if chunk:
        await process(chunk)

    result: dict[str, Any] = {"dry_run": not apply, **counts, "skipped": skipped, "samples": samples}
    if not apply:
        return result

    path = backup or f"fix_neighbour_line_backup_{datetime.utcnow():%Y%m%d_%H%M%S}.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump([{"_id": str(i), "old": old, "new": new} for i, new, old in updates], fh, default=str,
                  ensure_ascii=False)
    now = datetime.utcnow()
    written = 0
    for i in range(0, len(updates), BATCH):
        ops = [UpdateOne({"_id": oid}, {"$set": {**new, "updated_at": now}}) for oid, new, _ in updates[i:i + BATCH]]
        written += (await col.bulk_write(ops, ordered=False)).modified_count
    result.update(written=written, backup=path)
    from app.db.session import connect_to_mongo
    from app.services.market_stats import recompute_for_safe

    await connect_to_mongo()
    await recompute_for_safe(sorted(c for c in by_code if c))
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the corrections (default: dry run)")
    ap.add_argument("--backup", help="backup JSON path (apply only)")
    ap.add_argument("--limit", type=int, help="scan at most N offers")
    args = ap.parse_args()
    res = asyncio.run(run(args.apply, args.backup, args.limit))
    print(json.dumps(res, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
