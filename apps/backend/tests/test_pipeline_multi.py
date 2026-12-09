"""Several pipeline processes (PIPELINE_PROCESSES > 1): every guarantee the single process kept in memory
holds through MongoDB. Two "processes" here are two owner tokens against one database (mongomock runs
in one thread, so the races themselves are proven in tests/test_pipeline_multi_e2e.py against a real
MongoDB with real child processes)."""
import asyncio
import time
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from app.models.pipeline import PipelineUpload
from app.services import pipeline, pipeline_multi

A, B = "child0-test", "child1-test"


@pytest_asyncio.fixture
async def mdb(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.market_stats import WatchMarketStats
    from app.models.pipeline import PipelineGroupState, PipelineSeenMessage
    from app.models.watch import Watch

    client = AsyncMongoMockClient()
    await init_beanie(database=client["multi_test"],
                      document_models=[PipelineUpload, PipelineGroupState, PipelineSeenMessage, WatchMarketStats, Watch])
    monkeypatch.setattr(_settings(), "PIPELINE_PROCESSES", 4)
    monkeypatch.setattr(_settings(), "PIPELINE_WORKERS", 8)
    monkeypatch.setattr(_settings(), "PIPELINE_PARSE_PROCESSES", 4)
    pipeline_multi._state.update(child=False, supervisor=None, wake=None)
    yield client
    sup = pipeline_multi._state.get("supervisor")
    if sup is not None and not sup.done():
        sup.cancel()
    pipeline_multi._state.update(child=False, supervisor=None, wake=None)


def _settings():
    from app.core.config import settings

    return settings


async def _upload(group, minutes=0, backfill=False, status="received", attempts=0):
    up = PipelineUpload(group_name=group, chat_gridfs_id="x", chat_sha256=f"{group}{minutes}{backfill}",
                        status=status, attempts=attempts, backfill=backfill,
                        received_at=datetime.utcnow() - timedelta(minutes=100 - minutes))
    await up.insert()
    return up


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def test_default_is_one_process(monkeypatch):
    monkeypatch.setattr(_settings(), "PIPELINE_PROCESSES", 1)
    pipeline_multi._state["child"] = False
    assert pipeline_multi.enabled() is False
    assert pipeline_multi.process_count() == 1


def test_workers_and_parse_processes_are_totals_split_over_the_children(monkeypatch):
    s = _settings()
    monkeypatch.setattr(s, "PIPELINE_PROCESSES", 4)
    monkeypatch.setattr(s, "PIPELINE_WORKERS", 10)
    monkeypatch.setattr(s, "PIPELINE_PARSE_PROCESSES", 6)
    parts = [pipeline_multi.slot_overrides(i) for i in range(4)]
    assert sum(p["PIPELINE_WORKERS"] for p in parts) == 10
    assert sum(p["PIPELINE_PARSE_PROCESSES"] for p in parts) == 6
    assert all(p["PIPELINE_WORKERS"] >= 1 for p in parts)


def test_never_more_processes_than_workers(monkeypatch):
    monkeypatch.setattr(_settings(), "PIPELINE_PROCESSES", 8)
    monkeypatch.setattr(_settings(), "PIPELINE_WORKERS", 3)
    assert pipeline_multi.process_count() == 3
    monkeypatch.setattr(_settings(), "PIPELINE_WORKERS", 1)
    assert pipeline_multi.enabled() is False


def test_parse_processes_off_stays_off(monkeypatch):
    monkeypatch.setattr(_settings(), "PIPELINE_PARSE_PROCESSES", 0)
    assert "PIPELINE_PARSE_PROCESSES" not in pipeline_multi.slot_overrides(0)


# --------------------------------------------------------------------------- #
# Group lease: never two processes on one group
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_a_group_lease_has_one_holder(mdb):
    assert await pipeline_multi.acquire_lease("G", A) is True
    assert await pipeline_multi.acquire_lease("G", B) is False
    assert await pipeline_multi.acquire_lease("G", A) is False  # not re-entrant
    assert await pipeline_multi.acquire_lease("H", B) is True   # another group is free
    assert await pipeline_multi.leased_groups() == {"G", "H"}


@pytest.mark.asyncio
async def test_only_the_holder_releases_and_then_the_group_is_free(mdb):
    await pipeline_multi.acquire_lease("G", A)
    await pipeline_multi.release_lease("G", B)  # not the holder: no effect
    assert await pipeline_multi.acquire_lease("G", B) is False
    await pipeline_multi.release_lease("G", A)
    assert await pipeline_multi.acquire_lease("G", B) is True


@pytest.mark.asyncio
async def test_an_expired_lease_is_taken_over_and_a_renewed_one_is_not(mdb):
    await pipeline_multi.acquire_lease("G", A)
    coll = pipeline_multi._leases()
    await coll.update_one({"_id": "G"}, {"$set": {"expires_at": datetime.utcnow() - timedelta(seconds=1)}})
    assert await pipeline_multi.leased_groups() == set()  # a dead lease no longer blocks the group
    assert await pipeline_multi.acquire_lease("G", B) is True
    assert await pipeline_multi.renew_lease("G", A) is False  # A lost it
    assert await pipeline_multi.renew_lease("G", B) is True
    doc = await coll.find_one({"_id": "G"})
    assert doc["owner"] == B and doc["expires_at"] > datetime.utcnow() + timedelta(minutes=9)


@pytest.mark.asyncio
async def test_the_heartbeat_keeps_the_lease_and_the_claims_alive(mdb):
    await pipeline_multi.acquire_lease("G", A)
    await pipeline_multi.claim_keys(["k1"], "u1", A)
    soon = datetime.utcnow() + timedelta(seconds=5)
    await pipeline_multi._leases().update_one({"_id": "G"}, {"$set": {"expires_at": soon}})
    await pipeline_multi._claims().update_one({"_id": "k1"}, {"$set": {"expires_at": soon}})
    await pipeline_multi.renew("G", "u1", A)
    assert (await pipeline_multi._leases().find_one({"_id": "G"}))["expires_at"] > soon + timedelta(minutes=5)
    assert (await pipeline_multi._claims().find_one({"_id": "k1"}))["expires_at"] > soon + timedelta(minutes=5)


@pytest.mark.asyncio
async def test_two_processes_never_pick_the_same_group(mdb):
    g1a = await _upload("G1", 1)
    g1b = await _upload("G1", 2)
    g2 = await _upload("G2", 3)
    first = await pipeline_multi.next_upload(set(), set(), A)
    second = await pipeline_multi.next_upload(set(), set(), B)
    assert first.id == g1a.id and second.id == g2.id  # B skips G1 although G1b is older than G2
    assert await pipeline_multi.next_upload(set(), set(), B) is None  # nothing pickable: G1 and G2 are leased
    assert g1b.id not in (first.id, second.id)


@pytest.mark.asyncio
async def test_a_groups_uploads_go_in_received_order(mdb):
    old = await _upload("G1", 1)
    new = await _upload("G1", 2)
    got = await pipeline_multi.next_upload(set(), set(), A)
    assert got.id == old.id
    await pipeline_multi.release_lease("G1", A)
    # the old upload is processed (done); only then the next one is picked
    await PipelineUpload.get_motor_collection().update_one({"_id": old.id}, {"$set": {"status": "done"}})
    got = await pipeline_multi.next_upload(set(), set(), B)
    assert got.id == new.id


@pytest.mark.asyncio
async def test_the_upload_is_chosen_under_the_lease_not_from_a_stale_list(mdb):
    """Process B listed G1's older upload, but A finished it and released the lease before B took the
    lease: B must pick G1's *current* oldest upload, never the finished one."""
    old = await _upload("G1", 1)
    new = await _upload("G1", 2)
    coll = PipelineUpload.get_motor_collection()
    real_acquire = pipeline_multi.acquire_lease

    async def late(group, owner=None):
        # between B's listing and B's lease: A finishes `old` (lease already released)
        await coll.update_one({"_id": old.id}, {"$set": {"status": "done"}})
        return await real_acquire(group, owner)

    import app.services.pipeline_multi as pm
    orig = pm.acquire_lease
    pm.acquire_lease = late
    try:
        got = await pm.next_upload(set(), set(), B)
    finally:
        pm.acquire_lease = orig
    assert got.id == new.id


@pytest.mark.asyncio
async def test_live_uploads_before_backfills_and_backfill_newest_first(mdb):
    await _upload("G1", 1, backfill=True)
    bf_new = await _upload("G2", 5, backfill=True)
    live = await _upload("G3", 9)
    assert (await pipeline_multi.next_upload(set(), set(), A)).id == live.id
    assert (await pipeline_multi.next_upload(set(), set(), A)).id == bf_new.id


@pytest.mark.asyncio
async def test_uploads_out_of_attempts_and_seen_ones_are_not_picked(mdb):
    await _upload("G1", 1, attempts=pipeline.MAX_ATTEMPTS)
    tried = await _upload("G2", 2)
    assert await pipeline_multi.next_upload({str(tried.id)}, set(), A) is None


@pytest.mark.asyncio
async def test_the_same_upload_is_claimed_once(mdb, monkeypatch):
    up = await _upload("G1", 1)
    runs = []

    async def fake_claimed(upload):
        runs.append(1)
        await asyncio.sleep(0.05)
        return {"new_messages": 0}

    async def no_pause():
        return None

    async def no_delete(*a, **k):
        return None

    monkeypatch.setattr(pipeline, "_process_claimed", fake_claimed)
    monkeypatch.setattr(pipeline, "pause_reason", no_pause)
    monkeypatch.setattr(pipeline, "_delete", no_delete)
    results = await asyncio.gather(*(pipeline._process_one(str(up.id)) for _ in range(6)))
    assert len(runs) == 1 and sum(1 for r in results if r.get("skipped")) == 5


@pytest.mark.asyncio
async def test_process_upload_waits_for_a_group_held_by_another_process(mdb, monkeypatch):
    up = await _upload("G1", 1)
    await pipeline_multi.acquire_lease("G1", A)
    ran = []

    async def fake_one(upload_id):
        ran.append(upload_id)
        return {"ok": True}

    monkeypatch.setattr(pipeline, "_process_one", fake_one)
    monkeypatch.setattr(pipeline_multi, "LEASE_POLL_SECONDS", 0.01)
    task = asyncio.create_task(pipeline.process_upload(str(up.id)))
    await asyncio.sleep(0.1)
    assert ran == []  # the other process holds the group
    await pipeline_multi.release_lease("G1", A)
    assert await asyncio.wait_for(task, 5) == {"ok": True}
    assert ran == [str(up.id)]
    assert await pipeline_multi.leased_groups() == set()  # released again afterwards


# --------------------------------------------------------------------------- #
# In-flight message claims
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_a_message_is_claimed_by_one_run(mdb):
    assert await pipeline_multi.claim_keys(["a", "b"], "u1", A) == set()
    assert await pipeline_multi.claim_keys(["b", "c"], "u2", B) == {"b"}
    assert await pipeline_multi.claim_keys(["c"], "u3", B) == {"c"}  # c now belongs to u2


@pytest.mark.asyncio
async def test_released_and_expired_claims_can_be_taken(mdb):
    await pipeline_multi.claim_keys(["a", "b"], "u1", A)
    await pipeline_multi.release_claims(["a"], "u2")  # not its claim: no effect
    assert await pipeline_multi.claim_keys(["a"], "u2", B) == {"a"}
    await pipeline_multi.release_claims(["a"], "u1")
    assert await pipeline_multi.claim_keys(["a"], "u2", B) == set()
    await pipeline_multi._claims().update_one({"_id": "b"}, {"$set": {"expires_at": datetime.utcnow() - timedelta(seconds=1)}})
    assert await pipeline_multi.claim_keys(["b"], "u2", B) == set()  # the dead run's claim is no obstacle


@pytest.mark.asyncio
async def test_a_retried_upload_reclaims_its_own_stale_claims(mdb):
    await pipeline_multi.claim_keys(["a"], "u1", A)
    assert await pipeline_multi.claim_keys(["a"], "u1", B) == set()


@pytest.mark.asyncio
async def test_waiting_ends_when_the_claim_is_released_or_expired(mdb):
    await pipeline_multi.claim_keys(["a"], "u1", A)

    async def release():
        await asyncio.sleep(0.05)
        await pipeline_multi.release_claims(["a"], "u1")

    asyncio.create_task(release())
    t = time.monotonic()
    await pipeline_multi.wait_released(["a"], 5, poll=0.01)
    assert time.monotonic() - t < 2
    await pipeline_multi.claim_keys(["b"], "u1", A)
    t = time.monotonic()
    await pipeline_multi.wait_released(["b"], 0.1, poll=0.02)  # a hung owner: stop waiting after the timeout
    assert 0.09 <= time.monotonic() - t < 2


def _chat(*lines):
    ts = datetime.utcnow() - timedelta(hours=2)
    return "".join(f"[{(ts + timedelta(minutes=i)).strftime('%d.%m.%y, %H:%M:%S')}] +41 79 555 01 0{n}: {text}\n"
                   for i, (n, text) in enumerate(lines)).encode()


@pytest.mark.asyncio
async def test_a_repost_in_another_group_waits_for_the_run_that_parses_it(mdb, monkeypatch):
    """The same list arrives in two groups at once. The second run does not parse it; it waits for the
    first and counts it as a repost (the claim is in MongoDB, not in this process's dict)."""
    import app.api.v1.endpoints.whatsapp as wa

    monkeypatch.setattr(pipeline_multi, "CLAIM_POLL_SECONDS", 0.01)
    text = "WTS Rolex 126610LN full set 2023 12500 EUR"
    chats = {"u1": _chat((1, text)), "u2": _chat((1, text))}
    parsed, gate = [], asyncio.Event()

    async def fake_get(bucket, fid):
        return chats[fid]

    async def admin():
        return type("Admin", (), {"id": "admin"})()

    async def fake_generator(chat_txt, media, group_name, mode, ref, admin_id):
        if mode == "WTS":
            parsed.append(group_name)
            await gate.wait()
        return "run", {}

    async def fake_route(buckets, mode, ctx, media, admin):
        return {"new_order_ids": []}

    async def nothing(*a, **k):
        return None

    async def refresh(reposts):
        return 0, []

    monkeypatch.setattr(pipeline, "_get", fake_get)
    monkeypatch.setattr(pipeline, "_admin_user", admin)
    monkeypatch.setattr(pipeline, "_run_generator", fake_generator)
    monkeypatch.setattr(pipeline, "route_rows", fake_route)
    monkeypatch.setattr(pipeline, "_refresh_reposts", refresh)
    monkeypatch.setattr(wa, "dispatch_new_listings_safe", nothing)

    u1 = PipelineUpload(group_name="G1", chat_gridfs_id="u1", chat_sha256="1", status="processing")
    u2 = PipelineUpload(group_name="G2", chat_gridfs_id="u2", chat_sha256="2", status="processing")
    await u1.insert()
    await u2.insert()
    t1 = asyncio.create_task(pipeline._process_claimed(u1))
    await asyncio.sleep(0.2)  # run 1 claimed the message and is "parsing"
    t2 = asyncio.create_task(pipeline._process_claimed(u2))
    await asyncio.sleep(0.2)
    assert parsed == ["G1"] and not t2.done()  # run 2 waits instead of parsing
    gate.set()
    s1, s2 = await asyncio.wait_for(asyncio.gather(t1, t2), 10)
    assert parsed == ["G1"]  # parsed exactly once
    assert s2["reposts_waited"] == 1 and s2.get("parsed", 0) == 0
    assert await pipeline_multi._claims().count_documents({}) == 0  # all claims released


@pytest.mark.asyncio
async def test_when_the_other_run_failed_the_waiting_run_parses_the_message_itself(mdb, monkeypatch):
    import app.api.v1.endpoints.whatsapp as wa

    monkeypatch.setattr(pipeline_multi, "CLAIM_POLL_SECONDS", 0.01)
    text = "WTS Rolex 126610LN full set 2023 12500 EUR"
    chats = {"u1": _chat((1, text)), "u2": _chat((1, text))}
    parsed, gate = [], asyncio.Event()

    async def fake_get(bucket, fid):
        return chats[fid]

    async def admin():
        return type("Admin", (), {"id": "admin"})()

    async def fake_generator(chat_txt, media, group_name, mode, ref, admin_id):
        if mode == "WTS":
            parsed.append(group_name)
            if group_name == "G1":
                await gate.wait()
                raise RuntimeError("the first run broke")
        return "run", {}

    async def fake_route(buckets, mode, ctx, media, admin):
        return {"new_order_ids": []}

    async def nothing(*a, **k):
        return None

    async def refresh(reposts):
        return 0, []

    monkeypatch.setattr(pipeline, "_get", fake_get)
    monkeypatch.setattr(pipeline, "_admin_user", admin)
    monkeypatch.setattr(pipeline, "_run_generator", fake_generator)
    monkeypatch.setattr(pipeline, "route_rows", fake_route)
    monkeypatch.setattr(pipeline, "_refresh_reposts", refresh)
    monkeypatch.setattr(wa, "dispatch_new_listings_safe", nothing)

    u1 = PipelineUpload(group_name="G1", chat_gridfs_id="u1", chat_sha256="1", status="processing")
    u2 = PipelineUpload(group_name="G2", chat_gridfs_id="u2", chat_sha256="2", status="processing")
    await u1.insert()
    await u2.insert()
    t1 = asyncio.create_task(pipeline._process_claimed(u1))
    await asyncio.sleep(0.2)
    t2 = asyncio.create_task(pipeline._process_claimed(u2))
    await asyncio.sleep(0.2)
    gate.set()
    with pytest.raises(RuntimeError):
        await t1
    s2 = await asyncio.wait_for(t2, 10)
    assert parsed == ["G1", "G2"] and s2["parsed"] == 1  # the claim of the failed run does not block it


# --------------------------------------------------------------------------- #
# A dead child
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_a_dead_childs_leases_claims_and_uploads_are_released(mdb):
    up = await _upload("G1", 1, status="processing", attempts=1)
    other = await _upload("G2", 2, status="processing", attempts=1)
    await pipeline_multi.acquire_lease("G1", A)
    await pipeline_multi.acquire_lease("G2", B)
    await pipeline_multi.claim_keys(["a"], str(up.id), A)
    await pipeline_multi.claim_keys(["b"], str(other.id), B)
    out = await pipeline_multi.release_dead_owner(A)
    assert out == {"groups": 1, "requeued": 1, "failed": 0}
    coll = PipelineUpload.get_motor_collection()
    assert (await coll.find_one({"_id": up.id}))["status"] == "received"
    assert (await coll.find_one({"_id": other.id}))["status"] == "processing"  # B is alive
    assert await pipeline_multi.leased_groups() == {"G2"}
    assert await pipeline_multi._claims().count_documents({"owner": A}) == 0
    assert await pipeline_multi._claims().count_documents({"owner": B}) == 1
    assert await pipeline_multi.acquire_lease("G1", B) is True  # the group is free at once


@pytest.mark.asyncio
async def test_a_upload_that_keeps_killing_children_ends_failed(mdb):
    up = await _upload("G1", 1, status="processing", attempts=pipeline.MAX_ATTEMPTS)
    await pipeline_multi.acquire_lease("G1", A)
    out = await pipeline_multi.release_dead_owner(A)
    assert out["failed"] == 1 and out["requeued"] == 0
    doc = await PipelineUpload.get_motor_collection().find_one({"_id": up.id})
    assert doc["status"] == "failed" and "not retried" in doc["error"]


@pytest.mark.asyncio
async def test_an_expired_lease_of_a_dead_child_frees_the_group_without_the_supervisor(mdb):
    await pipeline_multi.acquire_lease("G1", A)
    await pipeline_multi._leases().update_one(
        {"_id": "G1"}, {"$set": {"expires_at": datetime.utcnow() - timedelta(seconds=1)}})
    up = await _upload("G1", 1)
    assert (await pipeline_multi.next_upload(set(), set(), B)).id == up.id


# --------------------------------------------------------------------------- #
# Supervisor
# --------------------------------------------------------------------------- #

class FakeProc:
    def __init__(self, target, args, name):
        self.args, self.name = args, name
        self.pid = 4000 + len(FakeCtx.made)
        self.exitcode = None
        self.started = False
        self.terminated = False

    def start(self):
        self.started = True

    def is_alive(self):
        return self.started and self.exitcode is None

    def join(self, timeout=None):
        pass

    def terminate(self):
        self.terminated = True
        self.exitcode = -15


class FakeCtx:
    made: list = []

    def Process(self, target, args, name):
        p = FakeProc(target, args, name)
        FakeCtx.made.append(p)
        return p


@pytest_asyncio.fixture
async def sup(mdb):
    FakeCtx.made = []
    return pipeline_multi.Supervisor(target=lambda *a: None, ctx=FakeCtx())


@pytest.mark.asyncio
async def test_no_child_while_nothing_waits(sup):
    await sup.cycle()
    assert FakeCtx.made == []


@pytest.mark.asyncio
async def test_children_start_in_proportion_to_the_groups_waiting_and_never_beyond_the_setting(sup):
    for i in range(3):
        await _upload(f"G{i}", i)
    await sup.cycle()
    assert len(FakeCtx.made) == 2  # 3 groups, 2 workers per child (8 workers / 4 processes)
    for i in range(3, 20):
        await _upload(f"G{i}", i)
    await sup.cycle()
    assert len(FakeCtx.made) == 4  # capped at PIPELINE_PROCESSES
    await sup.cycle()
    assert len(FakeCtx.made) == 4  # a further cycle starts nothing
    assert sorted(p.args[1] for p in FakeCtx.made) == [0, 1, 2, 3]
    assert sum(p.args[2]["PIPELINE_WORKERS"] for p in FakeCtx.made) == 8


@pytest.mark.asyncio
async def test_a_group_with_many_uploads_needs_one_child_not_many(sup):
    for i in range(30):
        await _upload("G1", i)
    await sup.cycle()
    assert len(FakeCtx.made) == 1


@pytest.mark.asyncio
async def test_a_child_that_exited_idle_is_not_restarted_without_work(sup):
    await _upload("G1", 1)
    await sup.cycle()
    FakeCtx.made[0].exitcode = 0
    await PipelineUpload.get_motor_collection().delete_many({})
    await sup.cycle()
    assert len(FakeCtx.made) == 1 and sup.children == {}


@pytest.mark.asyncio
async def test_a_crashed_child_is_cleaned_up_and_replaced(sup):
    up = await _upload("G1", 1)
    await sup.cycle()
    proc = FakeCtx.made[0]
    token = sup.children[0]["token"]
    # the child took the group and the upload, then crashed
    await PipelineUpload.get_motor_collection().update_one(
        {"_id": up.id}, {"$set": {"status": "processing", "attempts": 1}})
    await pipeline_multi.acquire_lease("G1", token)
    proc.exitcode = -9
    sup.not_before = 0
    await sup.cycle()
    doc = await PipelineUpload.get_motor_collection().find_one({"_id": up.id})
    assert doc["status"] == "received"
    assert await pipeline_multi.leased_groups() == set()
    # it died right after starting: the next start waits (no crash loop), then work resumes
    assert len(FakeCtx.made) == 1 and sup.not_before > time.monotonic()
    sup.not_before = 0
    await sup.cycle()
    assert len(FakeCtx.made) == 2


@pytest.mark.asyncio
async def test_a_paused_child_holds_back_new_children(sup, monkeypatch):
    retries = []
    monkeypatch.setattr(pipeline, "_schedule_retry", lambda delay=None: retries.append(delay))
    await _upload("G1", 1)
    await sup.cycle()
    FakeCtx.made[0].exitcode = pipeline_multi.PAUSED_EXIT_CODE
    await sup.cycle()
    assert len(FakeCtx.made) == 1 and retries == [None]  # waits the pause, retry scheduled like a paused drain
    assert sup.not_before > time.monotonic() + pipeline.PAUSE_RETRY_SECONDS - 5


@pytest.mark.asyncio
async def test_shutdown_stops_the_children(sup):
    await _upload("G1", 1)
    await sup.cycle()
    sup.stop(timeout=0.1)
    assert FakeCtx.made[0].terminated and sup.children == {}


@pytest.mark.asyncio
async def test_kick_starts_one_supervisor_not_a_drain(mdb, monkeypatch):
    monkeypatch.setattr(pipeline_multi, "Supervisor", lambda: type("S", (), {"run": staticmethod(_idle_run)})())
    pipeline._drain_task = None
    pipeline.kick_processing()
    pipeline.kick_processing()
    first = pipeline_multi._state["supervisor"]
    pipeline.kick_processing()
    assert pipeline_multi._state["supervisor"] is first  # one supervisor, however often it is kicked
    assert pipeline._drain_task is None  # the parent does not drain itself
    first.cancel()


async def _idle_run():
    await asyncio.sleep(60)


@pytest.mark.asyncio
async def test_with_one_process_kick_starts_the_drain_as_before(mdb, monkeypatch):
    monkeypatch.setattr(_settings(), "PIPELINE_PROCESSES", 1)
    started = []

    async def fake_drain():
        started.append(1)

    monkeypatch.setattr(pipeline, "_drain_received", fake_drain)
    pipeline._drain_task = None
    pipeline.kick_processing()
    await asyncio.sleep(0.05)
    assert started == [1] and pipeline_multi._state["supervisor"] is None


# --------------------------------------------------------------------------- #
# The child process: only the drain, no singletons
# --------------------------------------------------------------------------- #

def test_the_child_entry_point_does_not_start_the_background_jobs():
    import inspect

    child_src = "".join(inspect.getsource(f) for f in
                        (pipeline_multi.child_main, pipeline_multi._child_async, pipeline_multi.child_loop))
    assert "_start_background_jobs" not in child_src and "app.main" not in child_src
    for singleton in ("stats_flush_loop", "stall_alert_loop", "recover_interrupted_uploads", "queue_poll_loop",
                      "expiry_loop", "parser_audit_loop", "storage_loop", "thumbnail_loop", "send_daily_report"):
        assert singleton not in child_src


@pytest.mark.asyncio
async def test_a_child_exits_after_the_idle_time_and_wakes_for_work(mdb, monkeypatch):
    monkeypatch.setattr(pipeline_multi, "_parent_alive", lambda: True)
    monkeypatch.setattr(_settings(), "PIPELINE_CHILD_IDLE_SECONDS", 1)
    drained = []

    async def fake_drain(seen):
        drained.append(1)
        up = await PipelineUpload.find_one({"status": "received"})
        if up:
            up.status = "done"
            await up.save()
        return None

    monkeypatch.setattr(pipeline, "_drain_workers", fake_drain)
    task = asyncio.create_task(pipeline_multi.child_loop(poll=0.05))
    await asyncio.sleep(0.4)
    await _upload("G1", 1)  # work arrives while the child is idle
    code = await asyncio.wait_for(task, 10)
    assert code == 0 and len(drained) >= 2  # it drained again for the new upload, then left


@pytest.mark.asyncio
async def test_a_paused_drain_ends_the_child_with_the_pause_code(mdb, monkeypatch):
    monkeypatch.setattr(pipeline_multi, "_parent_alive", lambda: True)

    async def fake_drain(seen):
        return "AI provider openai is out of credit"

    monkeypatch.setattr(pipeline, "_drain_workers", fake_drain)
    assert await pipeline_multi.child_loop(poll=0.01) == pipeline_multi.PAUSED_EXIT_CODE


@pytest.mark.asyncio
async def test_a_child_whose_supervisor_is_gone_stops(mdb, monkeypatch):
    monkeypatch.setattr(pipeline_multi, "_parent_alive", lambda: False)
    assert await pipeline_multi.child_loop(poll=0.01) == 0


@pytest.mark.asyncio
async def test_a_drain_waits_for_groups_held_by_other_processes_instead_of_ending(mdb, monkeypatch):
    """Waiting uploads whose group another process holds: the workers keep polling and take the
    group when it is free; the drain does not end (and does not busy-loop)."""
    monkeypatch.setattr(pipeline, "QUEUE_POLL_SECONDS", 0.02)
    monkeypatch.setattr(_settings(), "PIPELINE_WORKERS", 2)
    pipeline_multi._state.update(child=True, token=B)
    up = await _upload("G1", 1)
    await pipeline_multi.acquire_lease("G1", A)
    processed = []

    async def fake_process(upload_id, leased=False):
        processed.append((upload_id, leased))
        await PipelineUpload.get_motor_collection().update_one({"_id": up.id}, {"$set": {"status": "done"}})
        return {}

    monkeypatch.setattr(pipeline, "process_upload", fake_process)
    drain = asyncio.create_task(pipeline._drain_workers(set()))
    await asyncio.sleep(0.2)
    assert not drain.done() and processed == []
    await pipeline_multi.release_lease("G1", A)
    assert await asyncio.wait_for(drain, 5) is None
    assert processed == [(str(up.id), True)]
    assert await pipeline_multi.leased_groups() == set()  # the worker released the group again


# --------------------------------------------------------------------------- #
# Market stats of the children
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_dirty_codes_of_a_child_are_recomputed_by_the_parent_once(mdb, monkeypatch):
    from app.services import market_stats as ms

    recomputed = []

    async def fake_recompute(codes):
        recomputed.append(list(codes))

    monkeypatch.setattr(ms, "_recompute_off_loop", fake_recompute)
    ms._dirty.clear()
    # two children mark overlapping codes and hand them over
    ms.mark_dirty(["A1", "B2"])
    assert await ms.push_dirty() == 2
    ms.mark_dirty(["B2", "C3"])
    assert await ms.push_dirty() == 2
    assert ms.dirty_count() == 0  # the child's set is empty after the hand-over
    # the parent's flush recomputes the union once
    assert await ms.flush_dirty() == 3
    assert recomputed == [["A1", "B2", "C3"]]
    assert await ms.flush_dirty() == 0  # nothing left, nothing recomputed twice
    assert recomputed == [["A1", "B2", "C3"]]


@pytest.mark.asyncio
async def test_a_code_marked_again_during_the_recompute_stays_dirty(mdb, monkeypatch):
    from app.services import market_stats as ms

    ms._dirty.clear()
    ms.mark_dirty(["A1"])
    await ms.push_dirty()

    async def recompute_and_remark(codes):
        await asyncio.sleep(0.01)  # a child marks A1 again while the parent recomputes
        ms.mark_dirty(["A1"])
        await ms.push_dirty()

    monkeypatch.setattr(ms, "_recompute_off_loop", recompute_and_remark)
    await ms.flush_dirty()
    left = await ms._dirty_collection().find({}).to_list(None)
    assert [d["_id"] for d in left] == ["A1"]  # recomputed again at the next flush


@pytest.mark.asyncio
async def test_failed_recompute_keeps_the_handed_over_codes(mdb, monkeypatch):
    from app.services import market_stats as ms

    async def boom(codes):
        raise RuntimeError("db down")

    monkeypatch.setattr(ms, "_recompute_off_loop", boom)
    ms._dirty.clear()
    ms.mark_dirty(["A1"])
    await ms.push_dirty()
    assert await ms.flush_dirty() == 0
    assert await ms._dirty_collection().count_documents({}) == 1


@pytest.mark.asyncio
async def test_with_one_process_the_database_is_not_involved(mdb, monkeypatch):
    from app.services import market_stats as ms

    monkeypatch.setattr(_settings(), "PIPELINE_PROCESSES", 1)
    called = []

    async def fake_recompute(codes):
        called.append(codes)

    async def forbidden():
        raise AssertionError("must not read the dirty collection with one process")

    monkeypatch.setattr(ms, "_recompute_off_loop", fake_recompute)
    monkeypatch.setattr(ms, "_pull_dirty", forbidden)
    ms._dirty.clear()
    ms.mark_dirty(["A1"])
    assert await ms.flush_dirty() == 1 and called == [["A1"]]


@pytest.mark.asyncio
async def test_imports_in_a_child_defer_while_the_push_task_runs(mdb, monkeypatch):
    from app.services import market_stats as ms

    monkeypatch.setattr(_settings(), "MARKET_STATS_FLUSH_SECONDS", 60)
    ms._flush_state["running"] = False
    assert ms.deferral_active() is False
    task = asyncio.create_task(ms.stats_push_loop())
    await asyncio.sleep(0.05)
    assert ms.deferral_active() is True
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert ms.deferral_active() is False


# --------------------------------------------------------------------------- #
# AI budget with several processes
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_ai_spend_of_several_processes_adds_up_in_the_database(mdb, monkeypatch):
    """record() is an $inc on one document: no process overwrites another's spend. Each process's
    allowed() reads at most CACHE_SECONDS old numbers, so the overshoot is bounded by what the other
    processes spend in that time (plus in-flight batches)."""
    from app.services import ai_budget

    monkeypatch.setattr(_settings(), "AI_DAILY_BUDGET_USD", 1.0)
    monkeypatch.setattr(ai_budget, "cost_usd", lambda model, usage: 0.5)
    ai_budget.reset()
    assert await ai_budget.allowed() is True   # process 1 reads 0.0 and caches it
    await ai_budget.record("m", {})            # process 1 spends 0.5 (its cache follows)
    cache_p1 = ai_budget._cache
    ai_budget.reset()                          # process 2 has its own cache
    await ai_budget.record("m", {})            # process 2 spends 0.5 without knowing process 1's number
    assert await ai_budget.spend_today(fresh=True) == pytest.approx(1.0)  # nothing was lost: one $inc document
    ai_budget._cache = cache_p1                # back in process 1: its number is < 30 s old and says 0.5
    assert await ai_budget.allowed() is True   # the bounded overshoot: the other process's spend of <= 30 s
    ai_budget._cache = (cache_p1[0], cache_p1[1], time.monotonic() - ai_budget.CACHE_SECONDS - 1)
    assert await ai_budget.allowed() is False  # after the cache time it sees the true total
    ai_budget.reset()


# --------------------------------------------------------------------------- #
# Status wording with several processes
# --------------------------------------------------------------------------- #

def test_the_stall_alert_counts_workers_over_all_processes(monkeypatch):
    from app.services import pipeline_alert

    monkeypatch.setattr(_settings(), "PIPELINE_PROCESSES", 4)
    monkeypatch.setattr(_settings(), "PIPELINE_WORKERS", 8)
    status = {
        "now": datetime.utcnow(), "lag_hours": 2, "oldest_live_waiting_since": datetime.utcnow() - timedelta(hours=3),
        "processing_uploads": 6, "workers": _settings().PIPELINE_WORKERS, "processed_last_hour": 40,
        "received_last_hour": 100, "no_upload_hours": 0, "last_upload_at": None, "window_hours": 2,
        "uploads_in_window": 0, "last_order_at": None, "waiting_uploads": 5, "oldest_waiting_since": None,
        "paused": None, "oldest_waiting_note": None, "failed_uploads_in_window": 0,
    }
    lines = pipeline_alert.alert_lines(status)
    assert any("6 of 8 workers are busy" in line for line in lines)
    assert sum(pipeline_multi.slot_overrides(i)["PIPELINE_WORKERS"] for i in range(4)) == 8


@pytest.mark.asyncio
async def test_a_message_saved_by_another_run_while_claiming_is_a_repost_and_leaves_no_claim(mdb, monkeypatch):
    """Another run finished this message between our first read of the seen messages and our claim:
    it is a repost now (not parsed), and the claim taken for it is released, not left to expire."""
    import app.api.v1.endpoints.whatsapp as wa

    text = "WTS Rolex 126610LN full set 2023 12500 EUR"
    parsed = []
    calls = {"n": 0}

    async def seen_late(keys):
        calls["n"] += 1
        return set() if calls["n"] == 1 else set(keys)  # saved by the other run meanwhile

    async def fake_get(bucket, fid):
        return _chat((1, text))

    async def admin():
        return type("Admin", (), {"id": "admin"})()

    async def fake_generator(chat_txt, media, group_name, mode, ref, admin_id):
        parsed.append(mode)
        return "run", {}

    async def fake_route(buckets, mode, ctx, media, admin):
        return {"new_order_ids": []}

    async def nothing(*a, **k):
        return None

    async def refresh(reposts):
        return 0, []

    monkeypatch.setattr(pipeline, "_seen_keys", seen_late)
    monkeypatch.setattr(pipeline, "_get", fake_get)
    monkeypatch.setattr(pipeline, "_admin_user", admin)
    monkeypatch.setattr(pipeline, "_run_generator", fake_generator)
    monkeypatch.setattr(pipeline, "route_rows", fake_route)
    monkeypatch.setattr(pipeline, "_refresh_reposts", refresh)
    monkeypatch.setattr(wa, "dispatch_new_listings_safe", nothing)
    up = PipelineUpload(group_name="G1", chat_gridfs_id="u1", chat_sha256="1", status="processing")
    await up.insert()
    stats = await pipeline._process_claimed(up)
    assert parsed == [] and stats["reposts_skipped"] == 1
    assert await pipeline_multi._claims().count_documents({}) == 0
