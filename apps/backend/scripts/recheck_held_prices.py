"""Re-check every held sell offer (Approval page, "Suspicious prices") with the CURRENT price rules.

Held offers are only re-checked when the dealer reposts the line, so a change of the rules (Dec 2026,
#146: corroboration by another dealer, two disagreeing offers, HKD/USD-only currency suggestion) never
reaches the offers already held. This runs ``price_flags.recheck_held`` on each of them: an offer that
passes becomes active, one that does not stays held with its new flag. Prices are not re-read here.

Dry run by default (counts + samples). ``--apply`` writes a JSON backup of status/price_flag first, then
updates, then recomputes the market stats of the touched watches. Nothing is deleted.

    railway run --service watchsphere-backend python scripts/recheck_held_prices.py [--apply --backup F]
"""
import argparse
import asyncio
import json
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


async def run(apply: bool, backup: str | None) -> dict:
    from app.db.session import connect_to_mongo
    from app.models.order import Order, OrderStatus, OrderType
    from app.services import fx, price_flags

    await connect_to_mongo()
    rates = await fx.load_rates()

    held = await Order.find({"status": OrderStatus.HELD.value, "order_type": OrderType.SELL.value}).to_list()
    pools = await price_flags.load_recheck_pools({o.ws_code for o in held if o.ws_code}, rates)
    released, still, causes = [], 0, Counter()
    old = {}
    for o in held:
        old[str(o.id)] = {"status": OrderStatus.HELD.value, "price_flag": o.price_flag}
        before = (o.price_flag or {}).get("cause")
        await price_flags.recheck_held(o, rates, pools=pools)
        if o.status == OrderStatus.ACTIVE:
            released.append((o, before))
        else:
            still += 1
            causes[(o.price_flag or {}).get("cause")] += 1

    # The recheck compares the STORED price. A price stored by an older parser (or taken from another watch's
    # line) can pass the check and still be wrong: release only when the current generator, reading the
    # offer's text again, gives exactly one row for this watch with the same price and currency.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from fix_neighbour_line_fields import _build_watch_index, replay
    from app.api.v1.endpoints.whatsapp import parse_csv_price

    watch_index = await _build_watch_index(Order.get_motor_collection().database)
    verified, unverified = [], Counter()
    for o, b in released:
        doc = {"source_text": o.source_text or "", "whatsapp_phone": o.whatsapp_phone, "ws_code": o.ws_code,
               "first_seen_at": getattr(o, "first_seen_at", None), "created_at": o.created_at,
               "source_group": getattr(o, "source_group", None)}
        if not doc["source_text"].strip() or b == "price_from_other_line":
            unverified["no_text_or_other_line"] += 1
            continue
        try:
            rows = replay(doc, watch_index)
        except Exception:
            unverified["replay_error"] += 1
            continue
        if len(rows) != 1:
            unverified[f"rows_{min(len(rows), 2)}"] += 1
            continue
        price, cur = parse_csv_price(rows[0].get("Preis") or "")
        if price is None or abs(price - (o.price or 0)) > 0.5 or (cur or "").upper() != (o.currency or "").upper():
            unverified["price_differs"] += 1
            continue
        verified.append((o, b))
    released_all = released
    released = verified

    random.seed(1)
    sample = random.sample(released, min(40, len(released)))
    result = {
        "apply": apply, "held": len(held), "pass_rules": len(released_all), "released": len(released),
        "kept_held_unverified_price": dict(unverified), "still_held": still,
        "still_held_by_cause": dict(causes),
        "released_by_old_cause": dict(Counter(b for _, b in released)),
        "unverified_samples": [{"ws_code": o.ws_code, "price": o.price, "currency": o.currency,
                                "text": (o.source_text or "")[:120]} for o, _ in [x for x in released_all if x not in verified][:15]],
        "samples": [{"id": str(o.id), "ws_code": o.ws_code, "price": o.price, "currency": o.currency,
                     "year": o.year, "condition": getattr(o.condition, "value", o.condition),
                     "old_cause": b, "text": (o.source_text or "")[:140]} for o, b in sample],
    }
    if not apply or not released:
        return result

    with open(backup, "w") as f:
        json.dump({str(o.id): old[str(o.id)] for o, _ in released}, f, default=str)
    os.chmod(backup, 0o600)
    col = Order.get_motor_collection()
    n = 0
    for o, _ in released:
        r = await col.update_one({"_id": o.id, "status": OrderStatus.HELD.value},
                                 {"$set": {"status": OrderStatus.ACTIVE.value, "price_flag": None}})
        n += r.modified_count
    from app.services.market_stats import recompute_for_safe

    await recompute_for_safe(sorted({o.ws_code for o, _ in released if o.ws_code}))
    result["written"] = n
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup")
    args = ap.parse_args()
    if args.apply and not args.backup:
        ap.error("--apply needs --backup")
    print(json.dumps(asyncio.run(run(args.apply, args.backup)), indent=1, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
