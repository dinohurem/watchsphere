"""Replay the parser on real data WITHOUT writing anything, then audit what it produced.

This is the tool to prove a parser fix on real files: run it before and after the change and compare
the findings per category.

    cd apps/backend
    # database from the environment (read-only use) ...
    MONGODB_URL=... MONGODB_DB_NAME=... python scripts/replay_latest_exports.py --exports 5
    # ... or straight from the Railway project (read in memory, never printed or stored)
    python scripts/replay_latest_exports.py --railway --exports 5

Sources, in this order (``--source auto``, the default):

1. ``exports``: the N most recent ``pipeline_uploads`` with status "done" whose raw files still exist. The
   worker DELETES an export (chat txt and media zip, Firebase or GridFS) as soon as it is processed, so on
   production this finds none: the script says so and falls back. A local file always works:
   ``--chat-file export_chat.txt --group "Some group"``.
2. ``offers``: the stored dealer lines. The most recent N active offers' ``source_text`` are put back into a
   synthetic WhatsApp export (one message per dealer message: sender phone, post time, text) and the
   generator reads them again with today's code. ``--only-flagged`` replays only the offers the audit
   flags right now, which is how a fix for a finding is verified: the finding must disappear.

What runs: ``wtb_wts_service.process_generation`` (the deterministic stages: message parsing, matching,
price, year, month, condition, currency, remark rules) on the production catalog, FX rates and remark rules
(read). What does not run: the OpenAI matching and verification passes and the photo analysis (stubbed, no
cost), the pipeline's routing/guard/import steps and every database write. A guard raises on any write
method of any collection, so a bug here cannot change production data.

Output: per audit category the count and examples of the replayed rows, and (offers source) a diff of the
replayed reading against the stored offer.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WRITE_METHODS = (
    "insert_one", "insert_many", "update_one", "update_many", "replace_one", "delete_one", "delete_many",
    "bulk_write", "find_one_and_update", "find_one_and_replace", "find_one_and_delete", "create_index",
    "create_indexes", "drop", "drop_index", "drop_indexes", "rename",
)


def install_write_guard() -> None:
    """Make every write method of every Motor collection (and GridFS upload) raise."""
    from motor.motor_asyncio import AsyncIOMotorCollection, AsyncIOMotorGridFSBucket

    def blocked(name):
        def _raise(*_a, **_k):
            raise RuntimeError(f"replay harness is read-only: {name} blocked")
        return _raise

    async def skipped(*_a, **_k):  # Beanie creates its indexes on init: skipped, nothing is written
        return []

    for name in WRITE_METHODS:
        if hasattr(AsyncIOMotorCollection, name):
            setattr(AsyncIOMotorCollection, name,
                    skipped if name in ("create_index", "create_indexes") else blocked(f"collection.{name}"))
    for name in ("upload_from_stream", "delete"):
        if hasattr(AsyncIOMotorGridFSBucket, name):
            setattr(AsyncIOMotorGridFSBucket, name, blocked(f"gridfs.{name}"))


def railway_env(service: str = "watchsphere-backend", cwd: Optional[str] = None) -> dict:
    """The service's variables, in memory only. Needs the Railway project linked in ``cwd`` (default: here)."""
    out = subprocess.run(["railway", "variables", "--service", service, "--json"], capture_output=True, text=True,
                         cwd=cwd)
    if out.returncode != 0:
        sys.exit("railway variables failed (is the CLI logged in and the project linked here?)")
    return json.loads(out.stdout)


def stub_ai_and_images() -> None:
    """No OpenAI call at all: matching, verification and the photo pass return nothing."""
    from app.core.config import settings
    from app.services import wtb_wts_service as gen

    settings.OPENAI_API_KEY = ""

    async def no_match(items, index, timeout=0, **_k):
        return []

    async def no_verify(items, index, mode, timeout=0, **_k):
        return []

    async def no_images(rows_matched, *a, **k):
        return [], 0, 0

    gen.batch_ai_match = no_match
    gen.batch_ai_verify = no_verify
    if hasattr(gen, "_image_analysis_pass"):
        async def image_pass(*a, **k):
            return [], 0, 0
        gen._image_analysis_pass = image_pass


async def init_db(url: str, name: str):
    from beanie import init_beanie
    from motor.motor_asyncio import AsyncIOMotorClient

    from app.db import session  # noqa: F401  (only to import the model list below)
    from app.models.order import Order
    from app.models.watch import Watch
    from app.models.app_settings import AppSettings
    from app.models.fx_rate import FxRate, FxRateHistory
    from app.models.remark_rule import RemarkRule, RemarkPlace
    from app.models.matching_rule import MatchingRule, MatchingRuleHit
    from app.models.pipeline import PipelineUpload
    from app.models.wtb_wts import WtbWtsRun

    client = AsyncIOMotorClient(url, serverSelectionTimeoutMS=30000)
    await init_beanie(database=client[name], document_models=[
        Order, Watch, AppSettings, FxRate, FxRateHistory, RemarkRule, RemarkPlace, MatchingRule,
        MatchingRuleHit, PipelineUpload, WtbWtsRun])
    return client[name]


# --------------------------------------------------------------------------- #
# Sources

async def exports_from_uploads(db, n: int, firebase_env: Optional[dict]) -> list[tuple[str, str]]:
    """[(group name, chat text)] of the N most recent done uploads whose file still exists."""
    fb = None
    if firebase_env and firebase_env.get("FIREBASE_SERVICE_ACCOUNT_JSON"):
        import firebase_admin
        from firebase_admin import credentials, storage

        cred = credentials.Certificate(json.loads(firebase_env["FIREBASE_SERVICE_ACCOUNT_JSON"]))
        app = firebase_admin.initialize_app(cred, {"storageBucket": firebase_env.get("FIREBASE_STORAGE_BUCKET")})
        fb = storage.bucket(app=app)
    out, missing, looked = [], 0, 0
    async for u in db.pipeline_uploads.find({"status": "done"}).sort("received_at", -1).limit(max(n * 4, 20)):
        looked += 1
        fid = str(u.get("chat_gridfs_id") or "")
        data = None
        try:
            if fid.startswith("fb:") and fb is not None:
                blob = fb.blob(fid[3:])
                data = blob.download_as_bytes() if blob.exists() else None
            elif fid and not fid.startswith("fb:"):
                from bson import ObjectId
                from motor.motor_asyncio import AsyncIOMotorGridFSBucket
                stream = await AsyncIOMotorGridFSBucket(db, bucket_name="pipeline_uploads").open_download_stream(ObjectId(fid))
                data = await stream.read()
        except Exception:
            data = None
        if data is None:
            missing += 1
            continue
        out.append((u["group_name"], data.decode("utf-8", errors="replace")))
        if len(out) >= n:
            break
    print(f"exports: looked at {looked} recent done upload(s), {missing} had no file any more "
          f"(the worker deletes an export once it is processed), {len(out)} replayable")
    return out


def synthetic_export(offers: list[dict]) -> dict[str, str]:
    """{group: chat text}: the stored dealer lines as an export, one message per (phone, post time, text)."""
    by_group: dict[str, dict[tuple, dict]] = defaultdict(dict)
    for o in offers:
        phone, text = o.get("whatsapp_phone"), (o.get("source_text") or "").strip()
        ts = o.get("created_at")
        if not phone or not text or not ts:
            continue
        by_group[o.get("source_group") or "Replay"].setdefault((phone, ts, text), o)
    out = {}
    for group, msgs in by_group.items():
        lines = []
        for (phone, ts, text), _o in sorted(msgs.items(), key=lambda kv: kv[0][1]):
            head = f"[{ts:%d.%m.%y}, {ts:%H:%M:%S}] {phone}: "
            body = text.split("\n")
            lines.append(head + body[0])
            lines.extend(body[1:])
        out[group] = "\n".join(lines) + "\n"
    return out


# --------------------------------------------------------------------------- #
# Generator and rows

def _num(v) -> Optional[float]:
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


_MY = re.compile(r"^\s*(?:(\d{1,2})\s*/\s*)?(\d{2}|\d{4})\s*$")


def _month_year(value: str) -> tuple[Optional[int], Optional[int]]:
    """'11/26' -> (11, 2026), '2022' -> (None, 2022); anything else -> (None, None)."""
    from app.services.ws_quality.dates import expand_year

    m = _MY.match(value or "")
    if not m:
        return None, None
    y = int(m.group(2))
    year = y if y > 99 else expand_year(y)
    return (int(m.group(1)) if m.group(1) else None), year


def row_to_order(row: dict, mode: str, i: int) -> dict:
    """An audit-shaped offer from a generator row (the fields the audit reads). Row columns: 'Preis' is
    '478,000 HKD', 'Monat/Jahr' is '11/26' or '2022', 'Zustand' is Used / Unworn."""
    meta = row.get("_meta") or {}
    cond = (row.get("Zustand") or "").strip() or None
    month, year = _month_year(row.get("Monat/Jahr") or "")
    pm = re.match(r"^\s*([\d.,]+)\s*([A-Za-z]{3})?\s*$", row.get("Preis") or "")
    ws = (row.get("WS-Code") or "").strip()
    return {
        "_id": f"replay-{mode}-{i}",
        "order_type": "sell" if mode == "WTS" else "buy",
        "ws_code": ws, "reference": ws.split()[0] if ws else None,
        "whatsapp_phone": (row.get("Nummer") or meta.get("sender_phone") or "").strip() or "replay",
        "source_text": meta.get("source_text") or row.get("Original Text") or "",
        "price": _num(pm.group(1)) if pm else None,
        "currency": ((pm.group(2) or "").upper() or None) if pm else None,
        "year": year, "watch_month": month, "year_raw": None,
        "condition": cond, "remarks": row.get("Bemerkungen"),
        "created_at": datetime.utcnow(), "date_from_photo": bool(meta.get("date_from_photo")),
    }


async def generate(chat_txt: str, group: str, ref: datetime) -> list[tuple[str, str, dict]]:
    """[(mode, bucket, row)] for WTS and WTB; deterministic stages only."""
    from app.services import wtb_wts_service as gen

    out = []
    for mode in ("WTS", "WTB"):
        result = await gen.process_generation(
            txt_content=chat_txt, mode=mode, ref_month=ref.month, ref_year=ref.year, group_name=group)
        for bucket, rows in (result.get("structured_rows") or {}).items():
            for row in rows:
                out.append((mode, bucket, row))
    return out


def audit_rows(produced: list[tuple[str, str, dict]], per_code: int) -> tuple[Counter, dict, list[dict]]:
    from app.services import parser_audit as pa

    orders = [row_to_order(r, mode, i) for i, (mode, bucket, r) in enumerate(produced) if bucket == "matched"]
    findings = [f for o in orders for f in pa.audit_order(o)]
    counts, examples = pa.summarise(findings, per_code)
    return Counter(counts), examples, orders


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exports", type=int, default=5, help="number of recent exports / groups to replay")
    ap.add_argument("--source", choices=("auto", "exports", "offers"), default="auto")
    ap.add_argument("--chat-file", help="a local WhatsApp export .txt (needs --group)")
    ap.add_argument("--group", default="Replay")
    ap.add_argument("--offers", type=int, default=2000, help="offers source: how many recent offers to replay")
    ap.add_argument("--only-flagged", action="store_true", help="offers source: only offers the audit flags now")
    ap.add_argument("--railway", action="store_true", help="read MONGODB_URL (and Firebase) from the Railway project")
    ap.add_argument("--railway-dir", help="folder the Railway CLI project is linked in (default: cwd)")
    ap.add_argument("--examples", type=int, default=3)
    args = ap.parse_args()

    env = railway_env(cwd=args.railway_dir) if args.railway else dict(os.environ)
    url, name = env.get("MONGODB_URL"), env.get("MONGODB_DB_NAME") or "watchsphere"
    if not url:
        sys.exit("Set MONGODB_URL (and MONGODB_DB_NAME) or pass --railway")
    install_write_guard()
    stub_ai_and_images()
    db = await init_db(url, name)

    from app.services import parser_audit as pa

    exports: list[tuple[str, str]] = []
    source = args.source
    if args.chat_file:
        exports = [(args.group, Path(args.chat_file).read_text(encoding="utf-8", errors="replace"))]
        source = "exports"
    elif source in ("auto", "exports"):
        exports = await exports_from_uploads(db, args.exports, env if args.railway else None)
        if exports:
            source = "exports"
        elif source == "exports":
            sys.exit("no replayable export (use --chat-file, or --source offers)")
        else:
            source = "offers"
            print("falling back to the stored dealer lines (source=offers)")

    stored: dict[tuple, dict] = {}
    if source == "offers":
        fields = {k: 1 for k in ("ws_code", "reference", "aliases", "whatsapp_phone", "source_text", "source_group",
                                 "price", "currency", "year", "watch_month", "condition", "created_at", "order_type")}
        cur = db.orders.find({"status": "active", "source_text": {"$nin": [None, ""]},
                              "whatsapp_phone": {"$nin": [None, ""]}, "superseded_by": None, "order_type": "sell"},
                             fields).sort("created_at", -1).limit(args.offers * (100 if args.only_flagged else 1))
        offers = [o async for o in cur]
        if args.only_flagged:
            offers = [o for o in offers if pa.audit_order(o)][: args.offers]
        for o in offers:
            stored.setdefault(((o.get("whatsapp_phone") or "").strip(), pa._norm(o.get("ws_code") or "")), []).append(o)
        by_group = synthetic_export(offers)
        exports = list(by_group.items())
        print(f"offers: {len(offers)} stored offer(s) put back into {len(exports)} synthetic export(s)")

    produced_all: list[tuple[str, str, dict]] = []
    ref = datetime.utcnow()
    for group, chat in exports:
        rows = await generate(chat, group, ref)
        print(f"  {group[:40]!r}: {len(rows)} row(s) "
              f"({Counter(b for _m, b, _r in rows).most_common()})")
        produced_all.extend(rows)

    counts, examples, orders = audit_rows(produced_all, max(args.examples, 1))
    print(f"\nsource={source}; {len(orders)} matched row(s) audited; "
          f"{sum(counts.values())} finding(s) (DUPLICATE_LINE is a database check and is not run here)")
    for code in pa.CODES:
        if not counts.get(code):
            continue
        print(f"\n{code}: {counts[code]}")
        for ex in examples[code][: args.examples]:
            print(f"  {ex['ws_code']} | {ex['line']!r}")
            print(f"      price={ex['price']} {ex['currency']} year={ex['year']} month={ex['month']} -> {ex['why']}")

    if source == "offers":
        diff = Counter()
        shown = 0
        for o in orders:
            key = ((o["whatsapp_phone"] or "").strip(), pa._norm(o["ws_code"]))
            # the stored offers of this dealer + watch whose line is the replayed line
            olds = [x for x in stored.get(key, []) if pa.lifecycle.line_key(x.get("source_text")) ==
                    pa.lifecycle.line_key(o["source_text"])]
            if not olds:
                diff["replayed offer not among the stored ones"] += 1
                continue
            for f, getter, new in (("price", lambda x: x.get("price"), o["price"]),
                                   ("year", lambda x: x.get("year"), o["year"]),
                                   ("month", lambda x: x.get("watch_month"), o["watch_month"]),
                                   ("condition", lambda x: x.get("condition"), o["condition"])):
                if all((getter(x) or None) != (new or None) for x in olds):  # no stored copy agrees
                    diff[f] += 1
                    if shown < args.examples * 4:
                        shown += 1
                        print(f"  DIFF {f}: stored {getter(olds[0])!r} -> replay {new!r} | {o['ws_code']} | "
                              f"{o['source_text'][:100]!r}")
        print("\nreplay vs stored offer (fields that changed):", dict(diff) or "none")


if __name__ == "__main__":
    asyncio.run(main())
