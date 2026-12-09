"""Helpers of tests/test_pipeline_multi_e2e.py: a real MongoDB, real child processes.

Run as a script (``python tests/pipeline_e2e_support.py run|contend-leases|contend-claims ...``) so each
case is a fresh interpreter, exactly like the worker service. The generator and the routing are
replaced by a synthetic CPU-heavy step; everything else is the real pipeline code: GridFS storage,
the atomic upload claim, the group leases, the message claims, the seen messages, the watermark, the
heartbeat, the supervisor and the spawned children.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from datetime import datetime, timedelta

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

URL = os.environ.get("E2E_MONGO_URL", "mongodb://localhost:27033")
PHONE = "+4179555{:04d}"


def prepare_env(db_name: str, processes: int, workers: int, parse: int = 0, cpu_ms: int = 0) -> None:
    os.environ.update({
        "MONGODB_URL": URL, "MONGODB_DB_NAME": db_name,
        "PIPELINE_FILES_IN_FIREBASE": "false", "PIPELINE_PROCESSES": str(processes),
        "PIPELINE_WORKERS": str(workers), "PIPELINE_PARSE_PROCESSES": str(parse),
        "PIPELINE_CHILD_IDLE_SECONDS": os.environ.get("PIPELINE_CHILD_IDLE_SECONDS", "3"),
        "PIPELINE_PAUSE_DISK_PERCENT": "0", "PIPELINE_PAUSE_DATA_MB": "0", "MARKET_STATS_FLUSH_SECONDS": "0",
        "OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": "", "E2E_CPU_MS": str(cpu_ms),
    })


# --------------------------------------------------------------------------- #
# Synthetic data
# --------------------------------------------------------------------------- #

def chat_for(group: int, rnd: int, groups: int, base: datetime) -> bytes:
    """Export of ``group`` for hourly round ``rnd``: 5 messages only this group has and 3 lists that
    other groups repost in the same round (same dealer, same text, 5 of 20 groups each)."""
    lines = []
    t = base + timedelta(minutes=rnd * 10, seconds=group * 7)
    n = 0

    def add(sender: str, body: str) -> None:
        nonlocal n
        n += 1
        ts = (t + timedelta(seconds=n)).strftime("%d.%m.%y, %H:%M:%S")
        lines.append(f"[{ts}] {sender}: {body}\n")

    for i in range(5):
        add(PHONE.format(group * 10 + i), f"WTS Rolex 12661{i}LN full set unique g{group} r{rnd} {i} 12500 EUR")
    for j in range(3):
        if group % 4 == (rnd + j) % 4:
            add(PHONE.format(9000 + j), f"WTS Patek 571{j}/1A shared list round {rnd} item {j} 54000 EUR")
    return "".join(lines).encode()


def expected_keys(groups: int, rounds: int, base: datetime) -> set:
    from app.services.pipeline import message_key, split_messages

    keys = set()
    for r in range(rounds):
        for g in range(groups):
            for m in split_messages(chat_for(g, r, groups, base).decode()):
                keys.add(message_key(m["sender"], m["body"]))
    return keys


async def queue_uploads(groups: int, rounds: int) -> datetime:
    from app.services import pipeline

    base = datetime.fromisoformat(os.environ["E2E_BASE"]) if os.environ.get("E2E_BASE") else (
        datetime.now(__import__('datetime').timezone.utc).replace(tzinfo=None) - timedelta(days=3))
    for r in range(rounds):
        for g in range(groups):
            await pipeline.store_upload(f"E2E group {g:02d}", chat_for(g, r, groups, base), None)
    return base


# --------------------------------------------------------------------------- #
# The synthetic generator step and the instrumentation
# --------------------------------------------------------------------------- #

def _burn(ms: int) -> None:
    """CPU work in the event loop thread, like the real generator step holds the GIL."""
    end = time.process_time() + ms / 1000.0
    x = 0
    while time.process_time() < end:
        x = (x * 31 + 7) % 1000003


def install_synthetic() -> None:
    from pymongo import UpdateOne

    import app.api.v1.endpoints.whatsapp as wa
    from app.models.pipeline import PipelineUpload
    from app.services import pipeline

    cpu_ms = int(os.environ.get("E2E_CPU_MS", "0"))
    db = lambda: PipelineUpload.get_motor_collection().database  # noqa: E731

    async def admin():
        return type("Admin", (), {"id": "e2e-admin"})()

    async def run_generator(chat_txt, media, group_name, mode, ref, admin_id):
        rows = []
        if mode == "WTS":
            msgs = pipeline.split_messages(chat_txt)
            parsed = [{"key": pipeline.message_key(m["sender"], m["body"]), "group": group_name,
                       "pid": os.getpid(), "at": time.time()} for m in msgs]
            if parsed:
                await db()["e2e_parsed"].insert_many(parsed)
            _burn(cpu_ms)                       # the CPU-bound matching of the export
            await asyncio.sleep(0.05)           # and a wait for the AI
            rows = [{"key": p["key"], "group": group_name} for p in parsed]
        return "run", {"matched": rows}

    async def route_rows(buckets, mode, ctx, media, adm):
        new_ids = []
        ops = [UpdateOne({"_id": r["key"]}, {"$setOnInsert": {"group": r["group"], "mode": mode},
                                              "$inc": {"n": 1}}, upsert=True) for r in buckets.get("matched", [])]
        if ops:
            res = await db()["e2e_orders"].bulk_write(ops, ordered=False)
            new_ids = [str(v) for v in res.upserted_ids.values()]
        return {"new_order_ids": new_ids, "imported": len(ops)}

    async def refresh(reposts):
        return 0, []

    async def nothing(*a, **k):
        return None

    real_one = pipeline._process_one

    async def timed_one(upload_id):
        start = time.time()
        doc = await PipelineUpload.get_motor_collection().find_one({"_id": __import__("bson").ObjectId(upload_id)},
                                                                    {"group_name": 1, "received_at": 1})
        out = await real_one(upload_id)
        if not out.get("skipped"):
            await db()["e2e_runs"].insert_one({
                "upload_id": upload_id, "group": doc["group_name"], "received_at": doc["received_at"],
                "start": start, "end": time.time(), "pid": os.getpid(), "result": sorted(out)[:3]})
        return out

    pipeline.QUEUE_POLL_SECONDS = 0.2  # idle workers look again quickly, so timings are not rounded to 5 s
    pipeline._admin_user = admin
    pipeline._run_generator = run_generator
    pipeline.route_rows = route_rows
    pipeline._refresh_reposts = refresh
    pipeline._process_one = timed_one
    wa.dispatch_new_listings_safe = nothing


def child_target(token, slot, overrides, parent_pid):
    """Spawned child: the synthetic step, then the real child_main."""
    install_synthetic()
    from app.services import pipeline_multi

    pipeline_multi.child_main(token, slot, overrides, parent_pid)


# --------------------------------------------------------------------------- #
# Runner: queue, drain with one process or a supervisor, report
# --------------------------------------------------------------------------- #

async def _waiting_or_running() -> int:
    from app.models.pipeline import PipelineUpload

    return await PipelineUpload.get_motor_collection().count_documents({"status": {"$in": ["received", "processing"]}})


async def run_case(args) -> dict:
    from app.db.session import close_mongo_connection, connect_to_mongo
    from app.services import pipeline, pipeline_multi

    await connect_to_mongo()
    await pipeline_multi.ensure_indexes()
    base = await queue_uploads(args["groups"], args["rounds"])
    install_synthetic()
    total = args["groups"] * args["rounds"]
    t0 = time.time()
    out: dict = {"uploads": total}
    if args["processes"] <= 1:
        await pipeline._drain_workers(set())
        out["elapsed"] = time.time() - t0
    else:
        sup = pipeline_multi.Supervisor(target=child_target)
        killed = None
        while await _waiting_or_running():
            await sup.cycle()
            if args.get("kill_after") and killed is None and time.time() - t0 > args["kill_after"] and sup.alive():
                slot = sup.alive()[0]
                killed = {"slot": slot, "pid": sup.children[slot]["proc"].pid, "at": time.time()}
                os.kill(killed["pid"], 9)
            await asyncio.sleep(0.2)
        out["elapsed"] = time.time() - t0
        out["killed"] = killed
        out["peak_children"] = None
        # nothing left to do: the children leave by themselves
        t1 = time.time()
        while time.time() - t1 < 30:
            await sup.cycle()
            if not sup.children:
                break
            await asyncio.sleep(0.2)
        out["children_left_after_s"] = time.time() - t1
        out["children_still_running"] = len(sup.children)
        out["spawned"] = sup.spawned if hasattr(sup, "spawned") else None
        sup.stop()
    db = (await _db())
    out["report"] = await report(db, base, args["groups"], args["rounds"])
    await close_mongo_connection()
    return out


async def _db():
    from app.models.pipeline import PipelineUpload

    return PipelineUpload.get_motor_collection().database


async def report(db, base, groups, rounds) -> dict:
    from app.models.pipeline import PipelineUpload

    uploads = await PipelineUpload.get_motor_collection().find({}).to_list(None)
    runs = await db["e2e_runs"].find({}).to_list(None)
    parsed = await db["e2e_parsed"].find({}).to_list(None)
    orders = await db["e2e_orders"].find({}).to_list(None)
    leases = await db["pipeline_group_leases"].count_documents({"expires_at": {"$gt": datetime.now(__import__('datetime').timezone.utc).replace(tzinfo=None)}})
    claims = await db["pipeline_inflight_claims"].count_documents({})
    by_group: dict = {}
    for r in runs:
        by_group.setdefault(r["group"], []).append(r)
    overlaps, order_violations = 0, 0
    for g, rs in by_group.items():
        rs.sort(key=lambda r: r["start"])
        for a, b in zip(rs, rs[1:]):
            if b["start"] < a["end"]:
                overlaps += 1
            if b["received_at"] < a["received_at"]:
                order_violations += 1
    per_upload: dict = {}
    for r in runs:
        per_upload[r["upload_id"]] = per_upload.get(r["upload_id"], 0) + 1
    parsed_count: dict = {}
    for p in parsed:
        parsed_count[p["key"]] = parsed_count.get(p["key"], 0) + 1
    exp = expected_keys(groups, rounds, base)
    return {
        "status": {s: sum(1 for u in uploads if u["status"] == s) for s in {u["status"] for u in uploads}},
        "attempts_max": max((u["attempts"] for u in uploads), default=0),
        "runs": len(runs), "runs_per_upload_max": max(per_upload.values(), default=0),
        "uploads_never_run": sum(1 for u in uploads if str(u["_id"]) not in per_upload),
        "group_overlaps": overlaps, "group_order_violations": order_violations,
        "pids": sorted({r["pid"] for r in runs}),
        "expected_unique_messages": len(exp),
        "orders": len(orders), "orders_missing": len(exp - {o["_id"] for o in orders}),
        "orders_extra": len({o["_id"] for o in orders} - exp),
        "orders_routed_more_than_once": sum(1 for o in orders if o.get("n", 1) != 1),
        "messages_parsed_more_than_once": sum(1 for c in parsed_count.values() if c > 1),
        "orders_digest": __import__("hashlib").sha1("".join(sorted(o["_id"] for o in orders)).encode()).hexdigest(),
        "leases_left": leases, "claims_left": claims,
        "watermarks": {s["group_name"]: s["last_message_at"].isoformat() for s in
                       await db["pipeline_group_state"].find({}).to_list(None)},
    }


# --------------------------------------------------------------------------- #
# Contention: real processes against one lease / one set of keys
# --------------------------------------------------------------------------- #

async def contend_leases(rounds: int, seed: int) -> dict:
    import random

    from app.db.session import close_mongo_connection, connect_to_mongo
    from app.services import pipeline_multi

    await connect_to_mongo()
    pipeline_multi._state["token"] = f"contender-{os.getpid()}"
    db = await _db()
    rnd = random.Random(seed)
    held = violations = 0
    deadline = time.time() + 60
    while held < rounds and time.time() < deadline:
        if await pipeline_multi.acquire_lease("CONTENDED"):
            n = (await db["e2e_hold"].find_one_and_update(
                {"_id": "holders"}, {"$inc": {"n": 1}}, upsert=True, return_document=True))["n"]
            if n != 1:
                violations += 1
            held += 1
            await asyncio.sleep(rnd.random() * 0.004)
            await db["e2e_hold"].update_one({"_id": "holders"}, {"$inc": {"n": -1}})
            await pipeline_multi.release_lease("CONTENDED")
        else:
            await asyncio.sleep(rnd.random() * 0.002)
    await close_mongo_connection()
    return {"held": held, "violations": violations}


async def contend_claims(keys: int) -> dict:
    from app.db.session import close_mongo_connection, connect_to_mongo
    from app.services import pipeline_multi

    await connect_to_mongo()
    pipeline_multi._state["token"] = f"contender-{os.getpid()}"
    wanted = [f"key{i:04d}" for i in range(keys)]
    others = await pipeline_multi.claim_keys(wanted, f"upload-{os.getpid()}")
    mine = sorted(set(wanted) - others)
    await close_mongo_connection()
    return {"mine": mine}


async def race_import(dealers: int, start_at: float, group: str, decorate: str, condition: str) -> dict:
    """One import of ``dealers`` rows (one offer per dealer, the same line every process posts), started
    at ``start_at`` so two processes load their dealers' offers at the same moment."""
    from app.api.v1.endpoints import whatsapp
    from app.db.session import close_mongo_connection, connect_to_mongo
    from app.models.user import User
    from app.models.watch import Watch
    from app.models.whatsapp_import import WhatsAppImport

    await connect_to_mongo()
    if not await Watch.find_one({"ws_code": "126610LN"}):
        try:
            await Watch(brand="Rolex", model="Submariner", reference="126610LN", ws_code="126610LN",
                        dealer_id="x", status="active").insert()
        except Exception:
            pass  # the other process seeded it first
    rows = [{
        "Nachrichten Art": "WTS", "Marke": "Rolex", "WS-Code": "126610LN", "Monat/Jahr": "11/26",
        "Standort": "HK", "Zustand": condition, "Bemerkungen": "", "Preis": "105.000 HKD",
        "Nummer": f"+8521234{i:04d}", "Gruppe": group, "Nachricht gepostet am": "26.11.26 12:13:00",
        "_import": {"match_method": "exact", "source_text": f"{decorate}126610LN n11 105k hkd", "source_group": group},
    } for i in range(dealers)]
    admin = User.model_construct(email="a@b.c", name="A", role="admin")
    admin.id = "e2e-admin"
    rec = WhatsAppImport(filename=f"{group}.csv", group_name=group, imported_by="a", imported_by_name="a")
    await rec.insert()
    while time.time() < start_at:
        await asyncio.sleep(0.001)
    t0 = time.time()
    res = await whatsapp.import_order_rows(rows, [k for k in rows[0] if not k.startswith("_")], rec, admin,
                                           require_phone=True, dispatch_alerts=False, guard=False)
    out = {"new": len(res["new_order_ids"]), "refreshed": res["refreshed_orders"], "seconds": time.time() - t0}
    await close_mongo_connection()
    return out


def main(argv: list[str]) -> None:
    cmd, db_name = argv[1], argv[2]
    if cmd == "race-import":
        prepare_env(db_name, 1, 1)
        result = asyncio.run(race_import(int(argv[3]), float(argv[4]), argv[5], argv[6] if argv[6] != "-" else "", argv[7]))
    elif cmd == "run":
        processes, workers, parse, cpu_ms, groups, rounds = (int(x) for x in argv[3:9])
        kill_after = float(argv[9]) if len(argv) > 9 else 0
        prepare_env(db_name, processes, workers, parse, cpu_ms)
        result = asyncio.run(run_case({"processes": processes, "groups": groups, "rounds": rounds,
                                       "kill_after": kill_after}))
    elif cmd == "contend-leases":
        prepare_env(db_name, 4, 8)
        result = asyncio.run(contend_leases(int(argv[3]), int(argv[4])))
    elif cmd == "contend-claims":
        prepare_env(db_name, 4, 8)
        result = asyncio.run(contend_claims(int(argv[3])))
    else:
        raise SystemExit(f"unknown command {cmd}")
    print("E2E_RESULT " + json.dumps(result, default=str))


if __name__ == "__main__":
    main(sys.argv)
