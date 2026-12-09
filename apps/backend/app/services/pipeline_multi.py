"""Several pipeline processes (PIPELINE_PROCESSES > 1).

One Python process uses one core. Dec 2026: the worker (8 coroutines in one process) sat at ~1.0-1.3
vCPU on a 240 vCPU service, the event loop was the ceiling, and the queue only kept up by luck. With
PIPELINE_PROCESSES = N the worker service process becomes a supervisor and the uploads are drained
by up to N child processes. Everything the single process guaranteed in memory is kept across
processes with MongoDB, and nothing here is used while PIPELINE_PROCESSES is 1.

Guarantee                                   In one process (before)      Across processes
------------------------------------------  ---------------------------  --------------------------------
an upload is processed once                 find_one_and_update on       unchanged (atomic claim)
                                            status / attempts
one upload per group at a time              _active_groups + _group_lock lease per group: a document in
                                                                         ``pipeline_group_leases`` whose
                                                                         _id is the group (unique), taken
                                                                         by an upsert that only matches an
                                                                         expired lease; kept alive by the
                                                                         upload heartbeat (10 min expiry)
a group's uploads in received order         pick oldest first            the group's next upload is chosen
                                                                         under the lease, oldest first
a message is parsed by one run              _inflight dict               documents in
                                                                         ``pipeline_inflight_claims``
                                                                         (_id = message key, unique)
dead process frees its work                 (process = service)          supervisor releases a dead
                                                                         child's leases and claims and
                                                                         requeues its uploads; leases and
                                                                         claims also expire (TTL)
market stats of touched codes               set in the flush task's      children hand codes to
                                            process                      ``market_stats_dirty``; the
                                                                         parent's flush task recomputes
                                                                         the union once

Singletons (recovery sweep, stall alert, stats flush, expiry, audits, daily report) stay in the
supervisor process: children never run app.main's startup, only the drain.
"""
from __future__ import annotations

import asyncio
import logging
import math
import multiprocessing
import os
import sys
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Optional

from bson import ObjectId

logger = logging.getLogger(__name__)

LEASES = "pipeline_group_leases"
CLAIMS = "pipeline_inflight_claims"
# A lease or claim not renewed for this long is dead. Equal to pipeline.STALE_AFTER_SECONDS: the
# recovery sweep requeues an upload without heartbeat after the same time. The upload heartbeat
# (every 60 s) renews both, so a live upload never loses them.
LEASE_SECONDS = 10 * 60
CLAIM_SECONDS = 10 * 60
CLAIM_POLL_SECONDS = 2        # a run waiting for another run's message looks this often
LEASE_POLL_SECONDS = 2
SUPERVISE_SECONDS = 5         # the supervisor looks at the queue at least this often
CRASH_BACKOFF_SECONDS = 30    # a child that died within this long of starting delays the next start
PAUSED_EXIT_CODE = 75         # a child that stopped because processing is paused (EX_TEMPFAIL)

_state: dict[str, Any] = {
    "child": False,
    "token": f"p{os.getpid()}-{uuid.uuid4().hex[:6]}",
    "supervisor": None,
    "wake": None,
}


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def process_count() -> int:
    """Child processes the settings allow: PIPELINE_PROCESSES, never more than PIPELINE_WORKERS
    (every process runs at least one worker)."""
    from app.core.config import settings

    return max(1, min(int(settings.PIPELINE_PROCESSES or 1), int(settings.PIPELINE_WORKERS or 1)))


def is_child() -> bool:
    return bool(_state["child"])


def enabled() -> bool:
    """True when uploads are processed by several processes (in a child always)."""
    return is_child() or process_count() > 1


def token() -> str:
    """Identifies this process as the owner of leases and claims."""
    return _state["token"]


def _split(total: int, parts: int, slot: int) -> int:
    return total // parts + (1 if slot < total % parts else 0)


def slot_overrides(slot: int) -> dict[str, int]:
    """Settings of child ``slot``: PIPELINE_WORKERS and PIPELINE_PARSE_PROCESSES are totals, split
    evenly (earlier slots get the remainder)."""
    from app.core.config import settings

    n = process_count()
    out = {"PIPELINE_WORKERS": max(1, _split(int(settings.PIPELINE_WORKERS), n, slot))}
    if settings.PIPELINE_PARSE_PROCESSES > 0:
        out["PIPELINE_PARSE_PROCESSES"] = _split(int(settings.PIPELINE_PARSE_PROCESSES), n, slot)
    return out


# --------------------------------------------------------------------------- #
# Database helpers
# --------------------------------------------------------------------------- #

def _db():
    from app.models.pipeline import PipelineUpload

    return PipelineUpload.get_motor_collection().database


def _leases():
    return _db()[LEASES]


def _claims():
    return _db()[CLAIMS]


async def ensure_indexes() -> None:
    """TTL indexes so documents of dead processes disappear (liveness never depends on the TTL
    monitor: every check compares ``expires_at`` itself)."""
    for coll in (_leases(), _claims()):
        try:
            await coll.create_index("expires_at", expireAfterSeconds=0)
        except Exception as exc:
            logger.warning("pipeline_multi: could not create index on %s: %s", coll.name, str(exc)[:200])
    try:
        await _claims().create_index("upload_id")
        await _claims().create_index("owner")
    except Exception as exc:
        logger.warning("pipeline_multi: could not create claim indexes: %s", str(exc)[:200])


# --------------------------------------------------------------------------- #
# Group leases: one upload per group at a time, across processes
# --------------------------------------------------------------------------- #

async def acquire_lease(group: str, owner: Optional[str] = None) -> bool:
    """Take the group's lease. The upsert only matches an expired lease; when the lease document
    exists and is alive, the upsert's insert collides on _id (unique) and nothing is taken."""
    from pymongo.errors import DuplicateKeyError

    owner = owner or token()
    now = datetime.utcnow()
    try:
        await _leases().update_one(
            {"_id": group, "expires_at": {"$lt": now}},
            {"$set": {"owner": owner, "acquired_at": now, "expires_at": now + timedelta(seconds=LEASE_SECONDS)}},
            upsert=True)
    except DuplicateKeyError:
        return False
    return True


async def renew_lease(group: str, owner: Optional[str] = None) -> bool:
    res = await _leases().update_one(
        {"_id": group, "owner": owner or token()},
        {"$set": {"expires_at": datetime.utcnow() + timedelta(seconds=LEASE_SECONDS)}})
    return res.matched_count == 1


async def release_lease(group: str, owner: Optional[str] = None) -> None:
    """Free the lease (only if this owner still holds it)."""
    try:
        await _leases().delete_one({"_id": group, "owner": owner or token()})
    except Exception as exc:  # it expires on its own
        logger.warning("pipeline_multi: could not release the lease of %s: %s", group, str(exc)[:200])


async def leased_groups() -> set[str]:
    docs = await _leases().find({"expires_at": {"$gt": datetime.utcnow()}}, {"_id": 1}).to_list(None)
    return {d["_id"] for d in docs}


class group_lease:
    """``async with group_lease(group):`` waits for the group's lease (used when an upload is
    processed without the drain, which takes the lease while picking)."""

    def __init__(self, group: str, owner: Optional[str] = None, poll: Optional[float] = None) -> None:
        self.group, self.owner, self.poll = group, owner, poll

    async def __aenter__(self):
        while not await acquire_lease(self.group, self.owner):
            await asyncio.sleep(self.poll or LEASE_POLL_SECONDS)
        return self

    async def __aexit__(self, *exc) -> None:
        await release_lease(self.group, self.owner)


async def next_upload(seen: set[str], local_active: set[str], owner: Optional[str] = None, tries: int = 25):
    """The next waiting upload, with its group's lease held by ``owner`` (release it after the
    upload's status was written). Live uploads oldest first, then backfills newest first, only from
    groups nobody holds a lease on. The upload itself is chosen again under the lease, so a group's
    uploads always go in received order, whatever another process did meanwhile."""
    from app.models.pipeline import PipelineUpload, UploadStatus
    from app.services.pipeline import MAX_ATTEMPTS

    owner = owner or token()
    base: dict[str, Any] = {"status": UploadStatus.RECEIVED.value, "attempts": {"$lt": MAX_ATTEMPTS},
                            "_id": {"$nin": [ObjectId(i) for i in seen]}}

    async def best(extra: dict):
        q = {**base, **extra}
        nxt = await PipelineUpload.find({**q, "backfill": {"$ne": True}}).sort([("received_at", 1)]).limit(1).to_list()
        if not nxt:
            nxt = await PipelineUpload.find({**q, "backfill": True}).sort([("received_at", -1)]).limit(1).to_list()
        return nxt[0] if nxt else None

    for _ in range(tries):
        blocked = (await leased_groups()) | set(local_active)
        cand = await best({"group_name": {"$nin": list(blocked)}} if blocked else {})
        if cand is None:
            return None
        if not await acquire_lease(cand.group_name, owner):
            continue  # another process was faster; look again without that group
        mine = await best({"group_name": cand.group_name})
        if mine is not None:
            return mine
        await release_lease(cand.group_name, owner)
    return None


async def renew(group: str, upload_id: str, owner: Optional[str] = None) -> None:
    """Heartbeat of a running upload: keep its group lease and message claims alive."""
    if not await renew_lease(group, owner):
        logger.error("pipeline_multi: the lease of group %s was lost while %s is running", group, upload_id)
    await _claims().update_many(
        {"upload_id": upload_id}, {"$set": {"expires_at": datetime.utcnow() + timedelta(seconds=CLAIM_SECONDS)}})


# --------------------------------------------------------------------------- #
# In-flight message claims: a message is parsed by one run
# --------------------------------------------------------------------------- #

async def claim_keys(keys: list[str], upload_id: str, owner: Optional[str] = None) -> set[str]:
    """Claim these message keys for ``upload_id``. Returns the keys another upload holds (alive
    claims): the caller waits for them instead of parsing. Every other key is now claimed."""
    from pymongo.errors import BulkWriteError

    if not keys:
        return set()
    owner = owner or token()
    now = datetime.utcnow()
    # Claims of an earlier attempt of this upload and expired claims are free to take.
    await _claims().delete_many({"_id": {"$in": keys}, "$or": [{"upload_id": upload_id}, {"expires_at": {"$lt": now}}]})
    docs = [{"_id": k, "upload_id": upload_id, "owner": owner, "expires_at": now + timedelta(seconds=CLAIM_SECONDS)}
            for k in keys]
    try:
        await _claims().insert_many(docs, ordered=False)
        return set()
    except BulkWriteError as exc:
        errors = (exc.details or {}).get("writeErrors") or []
        if any(e.get("code") != 11000 for e in errors):
            raise
        return {docs[e["index"]]["_id"] for e in errors}


async def release_claims(keys: list[str], upload_id: str) -> None:
    if not keys:
        return
    try:
        await _claims().delete_many({"_id": {"$in": keys}, "upload_id": upload_id})
    except Exception as exc:  # they expire on their own
        logger.warning("pipeline_multi: could not release %d message claim(s): %s", len(keys), str(exc)[:200])


async def wait_released(keys: list[str], timeout: float, poll: Optional[float] = None) -> None:
    """Wait until none of ``keys`` is claimed by a live run any more (or ``timeout`` passed)."""
    pending = set(keys)
    deadline = time.monotonic() + timeout
    while pending:
        held = await _claims().find({"_id": {"$in": list(pending)}, "expires_at": {"$gt": datetime.utcnow()}},
                                    {"_id": 1}).to_list(None)
        pending = {d["_id"] for d in held}
        if not pending or time.monotonic() >= deadline:
            return
        await asyncio.sleep(poll or CLAIM_POLL_SECONDS)


# --------------------------------------------------------------------------- #
# A dead child
# --------------------------------------------------------------------------- #

async def release_dead_owner(owner: str) -> dict:
    """A child process died: free its leases and message claims and put its uploads back in the
    queue (or fail them once they used up MAX_ATTEMPTS, like the recovery sweep). The group lease
    guarantees the group has at most one ``processing`` upload, and it is this child's."""
    from app.models.pipeline import PipelineUpload, UploadStatus
    from app.services.pipeline import MAX_ATTEMPTS

    groups = [d["_id"] for d in await _leases().find({"owner": owner}, {"_id": 1}).to_list(None)]
    requeued = failed = 0
    if groups:
        coll = PipelineUpload.get_motor_collection()
        dead = {"status": UploadStatus.PROCESSING.value, "group_name": {"$in": groups}}
        gave_up = await coll.update_many(
            {**dead, "attempts": {"$gte": MAX_ATTEMPTS}},
            {"$set": {"status": UploadStatus.FAILED.value,
                      "error": "Interrupted by server restarts too often; not retried automatically"}})
        back = await coll.update_many(dead, {"$set": {"status": UploadStatus.RECEIVED.value}})
        failed, requeued = gave_up.modified_count, back.modified_count
        await _leases().delete_many({"owner": owner, "_id": {"$in": groups}})
    await _claims().delete_many({"owner": owner})
    return {"groups": len(groups), "requeued": requeued, "failed": failed}


# --------------------------------------------------------------------------- #
# Supervisor (the worker service's main process)
# --------------------------------------------------------------------------- #

class Supervisor:
    """Starts child processes while uploads wait, restarts crashed ones, collects dead ones' leases.
    Children exit by themselves after PIPELINE_CHILD_IDLE_SECONDS without work."""

    def __init__(self, target=None, ctx=None) -> None:
        self.target = target or child_main
        self.ctx = ctx or multiprocessing.get_context("spawn")  # never fork: Motor and asyncio threads
        self.children: dict[int, dict] = {}  # slot -> {"proc", "token", "started"}
        self.not_before = 0.0                # monotonic: no start before this (pause, crash loop)
        self.crashes = 0

    # -- queue ------------------------------------------------------------
    async def demand(self) -> int:
        """Child processes worth running now: one per ``PIPELINE_WORKERS / N`` groups with waiting
        uploads or running ones (only one upload per group runs at a time)."""
        from app.models.pipeline import PipelineUpload, UploadStatus
        from app.services.pipeline import MAX_ATTEMPTS

        coll = PipelineUpload.get_motor_collection()
        waiting = await coll.distinct("group_name", {"status": UploadStatus.RECEIVED.value,
                                                      "attempts": {"$lt": MAX_ATTEMPTS}})
        if not waiting:
            return 0
        running = await coll.count_documents({"status": UploadStatus.PROCESSING.value})
        per_child = max(1, math.ceil(slot_overrides(0)["PIPELINE_WORKERS"]))
        return min(process_count(), max(1, math.ceil((len(waiting) + running) / per_child)))

    # -- children ---------------------------------------------------------
    def alive(self) -> list[int]:
        return [s for s, c in self.children.items() if c["proc"].is_alive()]

    def spawn(self, slot: int) -> None:
        tok = f"child{slot}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        proc = self.ctx.Process(target=self.target, args=(tok, slot, slot_overrides(slot), os.getpid()),
                                name=f"pipeline-child-{slot}")
        proc.start()
        self.children[slot] = {"proc": proc, "token": tok, "started": time.monotonic()}
        logger.info("pipeline: started child process %d (pid %s, %s worker(s))", slot, proc.pid,
                    slot_overrides(slot)["PIPELINE_WORKERS"])

    async def reap(self) -> None:
        """Collect children that exited; free what a crashed one held."""
        from app.services import pipeline

        for slot, c in list(self.children.items()):
            proc = c["proc"]
            if proc.is_alive():
                continue
            proc.join(0)
            del self.children[slot]
            code = proc.exitcode
            freed = await release_dead_owner(c["token"])
            if code == 0:
                logger.info("pipeline: child process %d stopped (idle)", slot)
            elif code == PAUSED_EXIT_CODE:
                self.not_before = max(self.not_before, time.monotonic() + pipeline.PAUSE_RETRY_SECONDS)
                logger.warning("pipeline: child process %d stopped: processing is paused; trying again in %d min",
                               slot, pipeline.PAUSE_RETRY_SECONDS // 60)
                pipeline._schedule_retry()
            else:
                self.crashes += 1
                if time.monotonic() - c["started"] < CRASH_BACKOFF_SECONDS:
                    self.not_before = max(self.not_before, time.monotonic() + CRASH_BACKOFF_SECONDS * min(self.crashes, 10))
                logger.error("pipeline: child process %d died (exit code %s); freed %s", slot, code, freed)

    async def cycle(self) -> None:
        await self.reap()
        if time.monotonic() < self.not_before:
            return
        want = await self.demand()
        alive = self.alive()
        for slot in range(process_count()):
            if len(alive) >= want:
                break
            if slot not in self.children:
                self.spawn(slot)
                alive.append(slot)

    async def run(self) -> None:
        wake = _state["wake"]
        while True:
            try:
                await self.cycle()
            except Exception as exc:
                logger.exception("pipeline: supervisor cycle failed: %s", exc)
            try:
                await asyncio.wait_for(wake.wait(), SUPERVISE_SECONDS)
            except asyncio.TimeoutError:
                pass
            wake.clear()

    def stop(self, timeout: float = 10.0) -> None:
        """Shutdown: ask the children to stop; whatever they were running is requeued by recovery."""
        for c in self.children.values():
            if c["proc"].is_alive():
                c["proc"].terminate()
        deadline = time.monotonic() + timeout
        for c in self.children.values():
            c["proc"].join(max(0.0, deadline - time.monotonic()))
        self.children.clear()


def wake() -> None:
    """Start the supervisor (once) and make it look at the queue now."""
    loop = asyncio.get_running_loop()
    sup: Optional[asyncio.Task] = _state["supervisor"]
    if sup is None or sup.done() or sup.get_loop() is not loop:
        _state["wake"] = asyncio.Event()
        _state["supervisor_obj"] = Supervisor()
        _state["supervisor"] = loop.create_task(_state["supervisor_obj"].run())
    _state["wake"].set()


async def shutdown() -> None:
    sup = _state.get("supervisor")
    if sup is not None and not sup.done():
        sup.cancel()
    obj = _state.get("supervisor_obj")
    if obj is not None:
        await asyncio.get_running_loop().run_in_executor(None, obj.stop)


# --------------------------------------------------------------------------- #
# Child process
# --------------------------------------------------------------------------- #

def child_main(tok: str, slot: int, overrides: dict, parent_pid: int) -> None:
    """Entry point of a pipeline child (spawned). Only drains the queue: none of main.py's startup
    jobs run here, so every singleton job stays in the supervisor."""
    import logging as _logging

    _logging.basicConfig(level=_logging.INFO, format=f"%(levelname)s child{slot} %(name)s: %(message)s")
    from app.core.config import settings

    for key, value in overrides.items():
        setattr(settings, key, value)
    _state["child"] = True
    _state["token"] = tok
    try:
        code = asyncio.run(_child_async(slot))
    except KeyboardInterrupt:
        code = 0
    sys.exit(code)


def _parent_alive() -> bool:
    parent = multiprocessing.parent_process()
    return parent is None or parent.is_alive()


async def _child_async(slot: int) -> int:
    from app.db.session import close_mongo_connection, connect_to_mongo
    from app.services import market_stats
    from app.services import wtb_wts_service as gen

    await connect_to_mongo()
    push = asyncio.create_task(market_stats.stats_push_loop())
    try:
        return await child_loop()
    finally:
        push.cancel()
        try:
            await market_stats.push_dirty()  # the codes the last imports touched
        except Exception as exc:
            logger.warning("pipeline child %d: final stats hand-over failed: %s", slot, exc)
        gen._reset_parse_pool()
        await close_mongo_connection()


async def child_loop(poll: Optional[float] = None) -> int:
    """Drain, wait for more work, exit after PIPELINE_CHILD_IDLE_SECONDS without any. Returns the exit code."""
    from app.core.config import settings
    from app.services import pipeline

    poll = pipeline.QUEUE_POLL_SECONDS if poll is None else poll
    while True:
        if not _parent_alive():
            logger.warning("pipeline child: the supervisor is gone; stopping")
            return 0
        paused = await pipeline._drain_workers(set())
        if paused:
            logger.warning("pipeline child: processing paused (%s); stopping", paused)
            return PAUSED_EXIT_CODE
        idle_since = time.monotonic()
        while await pipeline._waiting_count(set()) == 0:
            if time.monotonic() - idle_since >= settings.PIPELINE_CHILD_IDLE_SECONDS:
                logger.info("pipeline child: idle for %d s; stopping", settings.PIPELINE_CHILD_IDLE_SECONDS)
                return 0
            if not _parent_alive():
                return 0
            await asyncio.sleep(poll)
