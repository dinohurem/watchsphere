"""READ-ONLY dry run of the duplicate-offer clean-up against production.

    python scripts/offer_collapse_dryrun.py /path/to/main/apps/backend      # directory `railway` is linked in

Reads MONGODB_URL (and MONGODB_DB_NAME) from `railway variables` in memory, never prints or stores them,
and only runs find() on `orders`. Reports what ``offer_dedupe.plan`` would supersede (new rules and, for
comparison, the rules before the fix), how many of the surplus offers of the audit remain, and why.
"""
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pymongo import MongoClient  # noqa: E402

from app.services import offer_dedupe  # noqa: E402
from app.services import offer_lifecycle as lifecycle  # noqa: E402

cwd = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
raw = subprocess.run(["railway", "variables", "--service", "watchsphere-backend", "--json"],
                     cwd=cwd, capture_output=True, text=True, check=True).stdout
env = json.loads(raw)
client = MongoClient(env["MONGODB_URL"], serverSelectionTimeoutMS=20000, readPreference="secondaryPreferred")
col = client[env.get("MONGODB_DB_NAME") or "watchsphere"]["orders"]
del raw, env

FIELDS = {"ws_code": 1, "whatsapp_phone": 1, "order_type": 1, "source_text": 1, "year": 1, "watch_month": 1,
          "year_raw": 1, "condition": 1, "price": 1, "currency": 1, "created_at": 1, "last_seen_at": 1,
          "source_group": 1, "first_seen_at": 1}
orders = list(col.find({"status": "active", "whatsapp_phone": {"$nin": [None, ""]}, "superseded_by": None}, FIELDS))
print("active imported offers scanned:", len(orders))
by_id = {o["_id"]: o for o in orders}


def surplus_combos(offers):
    c = defaultdict(list)
    for o in offers:
        c[(o["whatsapp_phone"], o["order_type"], (o.get("ws_code") or "").strip().upper(), o.get("price"), o.get("year"))].append(o)
    multi = {k: v for k, v in c.items() if len(v) > 1}
    return multi, sum(len(v) - 1 for v in multi.values())


multi, surplus = surplus_combos(orders)
print(f"strict combos (phone, side, ws_code, price, year) active more than once: {len(multi)}, surplus offers: {surplus}")

# --- the rules before the fix, for comparison ------------------------------------------------------------
_INV = re.compile("[​-‏‪-‮⁠-⁩﻿]")
old_line_key = lambda t: re.sub(r"[\s\xa0]+", " ", _INV.sub("", t or "").lower()).strip()  # noqa: E731
new_own, new_cond = lifecycle.own_line_key, lifecycle.identity_condition
lifecycle.own_line_key = lambda t, p=None, y=None: old_line_key(t)
lifecycle.identity_condition = lambda t, c: (c or "").strip().lower()
old_pairs = offer_dedupe.plan(orders)
lifecycle.own_line_key, lifecycle.identity_condition = new_own, new_cond
print("\nOLD rules would supersede:", len(old_pairs), dict(Counter(r for _, _, r in old_pairs)))

pairs = offer_dedupe.plan(orders)
print("NEW rules would supersede:", len(pairs), dict(Counter(r for _, _, r in pairs)))
assert len({p[0]["_id"] for p in pairs}) == len(pairs), "an offer would be superseded twice"
gone = {p[0]["_id"] for p in pairs}
assert not (gone & {p[1]["_id"] for p in pairs}), "a kept offer is also superseded (chain)"

# --- what remains of the audit's surplus -----------------------------------------------------------------
left = [o for o in orders if o["_id"] not in gone]
multi_left, surplus_left = surplus_combos(left)
print(f"\nafter the clean-up: strict combos still active more than once: {len(multi_left)}, surplus offers: {surplus_left}"
      f" (of {surplus}: {surplus - surplus_left} would go)")


def why(group):
    keys = {lifecycle.own_line_key(o.get("source_text"), o.get("price"), o.get("year")) for o in group}
    conds = {lifecycle.identity_condition(o.get("source_text"), o.get("condition")) for o in group}
    months = {o.get("watch_month") for o in group}
    cur = {(o.get("currency") or "").upper() for o in group}
    texts = [o.get("source_text") or "" for o in group]
    if any("\n" in t for t in texts) and len(keys) > 1:
        return "text is a whole message (several lines): which line belongs to which offer is unknown"
    if len(conds) > 1:
        return "the dealer's lines state different conditions (new vs used): kept as two pieces"
    if len(months) > 1:
        return "different card month (same year): two pieces"
    if len(cur) > 1:
        return "different currency"
    if len(keys) > 1:
        return "different line text beyond emoji/punctuation (wording, order of words, extra remarks)"
    return "other"


reasons = Counter()
reason_surplus = Counter()
examples = defaultdict(list)
for k, g in multi_left.items():
    r = why(g)
    reasons[r] += 1
    reason_surplus[r] += len(g) - 1
    if len(examples[r]) < 3:
        examples[r].append([(o.get("source_text") or "")[:110].replace("\n", " / ") + f"  [{o.get('condition')}, {o.get('source_group')}]" for o in g[:2]])
for r, n in reasons.most_common():
    print(f"  {n:6d} combos, {reason_surplus[r]:6d} surplus  {r}")
    for ex in examples[r]:
        print("        -", ex[0], "\n          ", ex[1] if len(ex) > 1 else "")

# --- 15 examples ----------------------------------------------------------------------------------------
import random  # noqa: E402

random.seed(9)
print("\n15 examples (kept vs superseded), random:")
for old, keep, reason in random.sample(pairs, min(15, len(pairs))):
    f = lambda o: (f"{(o.get('source_text') or '')[:90]!r} price={o.get('price')} {o.get('currency')} "  # noqa: E731
                   f"y={o.get('year')}/{o.get('watch_month')} cond={o.get('condition')} grp={o.get('source_group')} "
                   f"posted={o.get('created_at')}")
    print(f"- [{reason}] dealer ...{str(old['whatsapp_phone'])[-4:]} {old.get('order_type')} {old.get('ws_code')}")
    print("    kept      :", f(keep))
    print("    superseded:", f(old))

# how many pairs differ in what
diff = Counter()
for old, keep, _ in pairs:
    same_text = old_line_key(old.get("source_text")) == old_line_key(keep.get("source_text"))
    same_cond = (old.get("condition") or "") == (keep.get("condition") or "")
    diff[("same text" if same_text else "decoration/other text", "same condition" if same_cond else "different inferred condition")] += 1
print("\nsuperseded offers by what differs from the kept one:", dict(diff))

# how far apart in time the two copies were imported (first_seen_at is the import time)
gaps = Counter()
for old, keep, _ in pairs:
    a, b = old.get("first_seen_at"), keep.get("first_seen_at")
    if not a or not b:
        gaps["unknown"] += 1
        continue
    d = abs((a - b).total_seconds())
    gaps["<= 60 s" if d <= 60 else "<= 1 h" if d <= 3600 else "<= 1 day" if d <= 86400 else "> 1 day"] += 1
print("import-time gap between superseded and kept offer:", dict(gaps))
