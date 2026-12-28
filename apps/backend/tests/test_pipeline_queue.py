"""Processing queue: a few groups at a time (never one group twice at once),
live uploads oldest first then backfills, interrupted uploads requeued at
startup, process-pending answers without waiting. Every hourly export is
processed (none is superseded); re-sent lost exports come back as backfills."""
import asyncio
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from app.services import pipeline


@pytest_asyncio.fixture(autouse=True)
async def _stop_sweep():
    yield
    if pipeline._sweep_task and not pipeline._sweep_task.done():
        pipeline._sweep_task.cancel()
    pipeline._sweep_task = None


@pytest_asyncio.fixture
async def upload_db():
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.pipeline import PipelineUpload

    client = AsyncMongoMockClient()
    await init_beanie(database=client["queue_test"], document_models=[PipelineUpload])
    pipeline._drain_task = None
    pipeline._active_groups.clear()
    yield client
    if pipeline._drain_task and not pipeline._drain_task.done():
        pipeline._drain_task.cancel()
    pipeline._drain_task = None


async def _upload(group, minutes_ago, status="received", attempts=0, backfill=False):
    from app.models.pipeline import PipelineUpload

    up = PipelineUpload(group_name=group, chat_gridfs_id="0" * 24, chat_sha256=f"{group}-{minutes_ago}",
                        status=status, attempts=attempts, backfill=backfill,
                        received_at=datetime.utcnow() - timedelta(minutes=minutes_ago))
    await up.insert()
    return up


@pytest.fixture
def fake_processing(monkeypatch):
    """Replace the generator run: records order and the highest concurrency seen."""
    seen = {"order": [], "running": 0, "max_running": 0}

    seen["per_group"] = {}
    seen["max_per_group"] = 0

    async def fake(upload):
        g = upload.group_name
        seen["running"] += 1
        seen["per_group"][g] = seen["per_group"].get(g, 0) + 1
        seen["max_running"] = max(seen["max_running"], seen["running"])
        seen["max_per_group"] = max(seen["max_per_group"], seen["per_group"][g])
        await asyncio.sleep(0.01)
        seen["order"].append(g)
        seen["per_group"][g] -= 1
        seen["running"] -= 1
        return {"new_messages": 0}

    async def no_delete(bucket, file_id):
        return None

    monkeypatch.setattr(pipeline, "_process_claimed", fake)
    monkeypatch.setattr(pipeline, "_delete", no_delete)
    return seen


@pytest.mark.asyncio
async def test_uploads_run_in_parallel_up_to_the_worker_limit(upload_db, fake_processing, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 3)
    ups = [await _upload(f"G{i}", 10 - i) for i in range(6)]
    await asyncio.gather(*(pipeline.process_upload(str(u.id)) for u in ups))
    assert fake_processing["max_running"] == 3
    assert len(fake_processing["order"]) == 6


@pytest.mark.asyncio
async def test_never_two_uploads_of_one_group_at_once(upload_db, fake_processing, monkeypatch):
    from app.core.config import settings
    from app.models.pipeline import PipelineUpload

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 4)
    for i in range(4):
        await _upload("A", 60 - i)  # four hourly exports of one group
    await _upload("B", 30)
    pipeline.kick_processing()
    await pipeline._drain_task
    assert fake_processing["max_per_group"] == 1
    assert fake_processing["order"].count("A") == 4  # every hourly export, none superseded
    assert {u.status.value for u in await PipelineUpload.find_all().to_list()} == {"done"}


@pytest.mark.asyncio
async def test_live_uploads_go_before_backfills(upload_db, fake_processing, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 1)
    await _upload("old-backfill", 90, backfill=True)
    await _upload("live", 5)
    pipeline.kick_processing()
    await pipeline._drain_task
    assert fake_processing["order"] == ["live", "old-backfill"]


@pytest.mark.asyncio
async def test_worker_drains_received_oldest_first_and_skips_others(upload_db, fake_processing, monkeypatch):
    from app.core.config import settings
    from app.models.pipeline import PipelineUpload

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 1)

    await _upload("newer", 1)
    await _upload("older", 5)
    await _upload("done", 9, status="done", attempts=1)
    await _upload("used-up", 8, status="received", attempts=pipeline.MAX_ATTEMPTS)
    pipeline.kick_processing()
    pipeline.kick_processing()  # second kick reuses the running worker
    await pipeline._drain_task
    assert fake_processing["order"] == ["older", "newer"]
    statuses = {u.group_name: u.status.value for u in await PipelineUpload.find_all().to_list()}
    assert statuses == {"newer": "done", "older": "done", "done": "done", "used-up": "received"}


@pytest.mark.asyncio
async def test_startup_recovery_requeues_interrupted_and_gives_up_after_max(upload_db, fake_processing, monkeypatch):
    from app.models.pipeline import PipelineUpload

    monkeypatch.setattr(pipeline, "RECOVERY_RETRY_SECONDS", 0)

    await _upload("interrupted", 5, status="processing", attempts=1)
    await _upload("crashes-server", 6, status="processing", attempts=pipeline.MAX_ATTEMPTS)
    result = await pipeline.recover_interrupted_uploads(delay=0)
    assert result == {"requeued": 1, "failed": 1}
    await pipeline._drain_task
    by_group = {u.group_name: u for u in await PipelineUpload.find_all().to_list()}
    assert by_group["interrupted"].status.value == "done"
    assert by_group["crashes-server"].status.value == "failed"
    assert "restart" in by_group["crashes-server"].error
    assert fake_processing["order"] == ["interrupted"]


@pytest.mark.asyncio
async def test_queue_pending_retries_failed_and_returns_without_waiting(upload_db, fake_processing, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 1)
    await _upload("failed-once", 3, status="failed", attempts=1)
    await _upload("waiting", 2)
    queued = await pipeline.queue_pending(20)
    assert queued == 2
    assert fake_processing["order"] == []  # answered before processing ran
    await pipeline._drain_task
    assert fake_processing["order"] == ["waiting", "failed-once"]  # a retry waits behind the live uploads


# --- hourly exports, lost uploads and backfill ---------------------------------

@pytest.fixture
def stored(monkeypatch):
    files = {}

    async def put(bucket, data, filename, metadata=None):
        fid = f"f{len(files)}"
        files[fid] = data
        return fid

    async def get(bucket, file_id):
        return files[file_id]

    monkeypatch.setattr(pipeline, "_put", put)
    monkeypatch.setattr(pipeline, "_get", get)
    return files


@pytest.mark.asyncio
async def test_newer_hourly_export_does_not_replace_the_queued_one(upload_db, stored):
    from app.models.pipeline import PipelineUpload

    first, dup1 = await pipeline.store_upload("A", b"[25.11.26, 09:10:00] X: hour 9", None)
    second, dup2 = await pipeline.store_upload("A", b"[25.11.26, 10:10:00] X: hour 10", None)
    assert not dup1 and not dup2
    ups = await PipelineUpload.find_all().to_list()
    assert {u.status.value for u in ups} == {"received"} and len(ups) == 2
    assert not first.backfill and not second.backfill


@pytest.mark.asyncio
async def test_resent_superseded_file_is_accepted_as_backfill(upload_db, stored):
    from app.models.pipeline import PipelineUpload

    chat = b"[23.11.26, 03:10:00] X: lost hour"
    lost = PipelineUpload(group_name="A", chat_gridfs_id="gone", chat_sha256=pipeline.hashlib.sha256(chat).hexdigest(),
                          status="done", stats={"superseded_by": "x"})
    await lost.insert()
    up, duplicate = await pipeline.store_upload("A", chat, None)
    assert not duplicate and up.backfill and up.id != lost.id
    # Sent once more while queued (or after processing): now a real duplicate.
    again, duplicate = await pipeline.store_upload("A", chat, None)
    assert duplicate and again.id == up.id


@pytest.mark.asyncio
async def test_backfill_processes_messages_behind_the_watermark_and_keeps_it(upload_db, stored, monkeypatch):
    from beanie import init_beanie

    from app.models.pipeline import PipelineGroupState, PipelineUpload

    await init_beanie(database=upload_db["queue_test"], document_models=[PipelineUpload, PipelineGroupState])
    watermark = datetime(2026, 11, 25, 10, 55)
    await PipelineGroupState(group_name="A", last_message_at=watermark).insert()
    runs = []

    async def fake_generator(chat_txt, media, group_name, mode, ref, admin_id):
        runs.append(chat_txt)
        return f"run-{mode}", {}

    async def fake_route(buckets, mode, ctx, media, admin):
        return {"new_order_ids": []}

    async def admin():
        return type("Admin", (), {"id": "admin"})()

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(pipeline, "_run_generator", fake_generator)
    monkeypatch.setattr(pipeline, "route_rows", fake_route)
    monkeypatch.setattr(pipeline, "_admin_user", admin)
    monkeypatch.setattr(pipeline, "_delete", nothing)
    import app.api.v1.endpoints.whatsapp as wa
    monkeypatch.setattr(wa, "dispatch_new_listings_safe", nothing)

    chat = b"[23.11.26, 03:10:00] X: WTS 126610LN\n[23.11.26, 03:40:00] Y: WTB 5711\n"
    live, _ = await pipeline.store_upload("A", chat, None)
    stats = await pipeline.process_upload(str(live.id))
    assert stats["new_messages"] == 0 and runs == []  # behind the watermark: skipped

    up, _ = await pipeline.store_upload("A", chat + b"[23.11.26, 03:50:00] Z: more\n", None, backfill=True)
    stats = await pipeline.process_upload(str(up.id))
    assert stats["new_messages"] == 3 and len(runs) == 2
    assert (await PipelineGroupState.find_one({"group_name": "A"})).last_message_at == watermark


@pytest.mark.asyncio
async def test_recovery_retries_until_writes_work(upload_db, fake_processing, monkeypatch):
    calls = {"n": 0}
    real = pipeline._recover

    async def flaky(*args):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("over your space quota")
        return await real(*args)

    monkeypatch.setattr(pipeline, "_recover", flaky)
    monkeypatch.setattr(pipeline, "RECOVERY_RETRY_SECONDS", 0)
    await _upload("interrupted", 5, status="processing", attempts=1)
    assert await pipeline.recover_interrupted_uploads(delay=0) == {"requeued": 1, "failed": 0}
    assert calls["n"] == 3
    # The queue already started before recovery (startup kick); its follow-up round takes the requeued upload.
    for _ in range(5):
        await pipeline._drain_task
        await asyncio.sleep(0)
    assert fake_processing["order"] == ["interrupted"]


@pytest.mark.asyncio
async def test_startup_recovery_leaves_this_instances_running_uploads_alone(monkeypatch):
    """Dec 2026: recovery ran 31 min after start (slow cleanups first) and requeued 14 uploads
    this instance was still processing."""
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.pipeline import PipelineUpload, UploadStatus
    from app.services import pipeline

    await init_beanie(database=AsyncMongoMockClient()["rec_test"], document_models=[PipelineUpload])
    mine = PipelineUpload(group_name="A", chat_gridfs_id="a", chat_sha256="a", status="processing", attempts=1)
    left = PipelineUpload(group_name="B", chat_gridfs_id="b", chat_sha256="b", status="processing", attempts=1)
    await mine.insert()
    await left.insert()
    monkeypatch.setattr(pipeline, "kick_processing", lambda: None)
    monkeypatch.setattr(pipeline, "_claimed_here", {str(mine.id)})
    out = await pipeline._recover(PipelineUpload, UploadStatus)
    assert out["requeued"] == 1
    assert (await PipelineUpload.get(mine.id)).status == UploadStatus.PROCESSING
    assert (await PipelineUpload.get(left.id)).status == UploadStatus.RECEIVED


@pytest.mark.asyncio
async def test_backfills_run_newest_first_after_live(upload_db, fake_processing, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 1)
    await _upload("last-week", 9000, backfill=True)
    await _upload("yesterday", 900, backfill=True)
    await _upload("live-older", 20)
    await _upload("live-newer", 5)
    pipeline.kick_processing()
    await pipeline._drain_task
    assert fake_processing["order"] == ["live-older", "live-newer", "yesterday", "last-week"]


@pytest.mark.asyncio
async def test_workers_pick_different_uploads(upload_db, fake_processing, monkeypatch):
    """Dec 2026: all workers asked for the next upload at once, got the same one and waited on its
    group lock for the whole run; 8 workers processed 1-3 uploads at a time."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 4)
    real = pipeline._next_upload

    async def slow_next(seen):  # a real database evaluates the query, the answer arrives later
        found = await real(seen)
        await asyncio.sleep(0.001)
        return found

    monkeypatch.setattr(pipeline, "_next_upload", slow_next)
    for i in range(8):
        await _upload(f"G{i}", 20 - i)
    pipeline.kick_processing()
    await pipeline._drain_task
    assert fake_processing["max_running"] == 4
    assert sorted(fake_processing["order"]) == sorted(f"G{i}" for i in range(8))


@pytest.mark.asyncio
async def test_idle_workers_stay_for_uploads_that_arrive_while_one_is_busy(upload_db, monkeypatch):
    """8 Dec 2026: the queue ran empty, every worker but the one on a long upload left, and that one
    then processed each later hourly batch alone (1 of 8 workers, 9 h behind)."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 4)
    monkeypatch.setattr(pipeline, "QUEUE_POLL_SECONDS", 0.005)
    seen = {"running": 0, "max_running": 0, "done": []}
    long_started = asyncio.Event()

    async def fake(upload):
        seen["running"] += 1
        seen["max_running"] = max(seen["max_running"], seen["running"])
        if upload.group_name == "long":
            long_started.set()
            await asyncio.sleep(0.2)
        else:
            await asyncio.sleep(0.05)
        seen["done"].append(upload.group_name)
        seen["running"] -= 1
        return {"new_messages": 0}

    async def no_delete(bucket, file_id):
        return None

    monkeypatch.setattr(pipeline, "_process_claimed", fake)
    monkeypatch.setattr(pipeline, "_delete", no_delete)
    await _upload("long", 30)
    pipeline.kick_processing()
    await long_started.wait()
    await asyncio.sleep(0.02)  # the other workers have found the queue empty by now
    for i in range(6):  # the next hourly batch
        await _upload(f"G{i}", 10 - i)
    await pipeline._drain_task
    assert seen["max_running"] == 4
    assert sorted(seen["done"]) == sorted(["long"] + [f"G{i}" for i in range(6)])


@pytest.mark.asyncio
async def test_a_hung_upload_is_stopped_and_frees_its_worker(upload_db, monkeypatch):
    from app.core.config import settings
    from app.models.pipeline import PipelineUpload

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 1)
    monkeypatch.setattr(pipeline, "UPLOAD_TIMEOUT_SECONDS", 0.05)
    done = []

    async def fake(upload):
        if upload.group_name == "hung":
            await asyncio.sleep(30)
        done.append(upload.group_name)
        return {"new_messages": 0}

    async def no_delete(bucket, file_id):
        return None

    monkeypatch.setattr(pipeline, "_process_claimed", fake)
    monkeypatch.setattr(pipeline, "_delete", no_delete)
    hung = await _upload("hung", 30)
    await _upload("next", 10)
    pipeline.kick_processing()
    await asyncio.wait_for(pipeline._drain_task, 5)
    assert done == ["next"]
    again = await PipelineUpload.get(hung.id)
    # really queued again (it used to stay "failed" for good), behind the live uploads
    assert again.status.value == "received" and again.backfill and "queued again" in again.error
    for attempt in (2, 3):
        await asyncio.wait_for(pipeline.process_upload(str(hung.id)), 5)
        again = await PipelineUpload.get(hung.id)
        assert again.attempts == attempt
    assert again.status.value == "failed" and "not retried" in again.error


@pytest.mark.asyncio
async def test_a_worker_survives_an_error_outside_the_upload(upload_db, fake_processing, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "PIPELINE_WORKERS", 1)
    monkeypatch.setattr(pipeline, "QUEUE_POLL_SECONDS", 0.005)
    real = pipeline.process_upload
    calls = {"n": 0}

    async def flaky(upload_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("database went away")
        return await real(upload_id)

    monkeypatch.setattr(pipeline, "process_upload", flaky)
    await _upload("A", 20)
    await _upload("B", 10)
    pipeline.kick_processing()
    await asyncio.wait_for(pipeline._drain_task, 5)
    assert fake_processing["order"] == ["B"]  # the only worker went on to the next upload


# --- abandoned uploads (deploy overlap, Dec 2026) ----------------------------------

async def _processing(group, heartbeat_minutes_ago):
    from app.models.pipeline import PipelineUpload

    up = await _upload(group, 30, status="processing", attempts=1)
    if heartbeat_minutes_ago is not None:
        up.heartbeat_at = datetime.utcnow() - timedelta(minutes=heartbeat_minutes_ago)
        await up.save()
    return up


@pytest.mark.asyncio
async def test_recovery_leaves_uploads_with_a_fresh_heartbeat_alone(upload_db, monkeypatch):
    """The old instance of a deploy is still running these: requeueing them would run them twice."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    monkeypatch.setattr(pipeline, "kick_processing", lambda: None)
    alive = await _processing("alive", 1)
    gone = await _processing("gone", 11)
    legacy = await _processing("legacy", None)  # claimed by code without heartbeats
    out = await pipeline._recover(PipelineUpload, UploadStatus)
    assert out == {"requeued": 2, "failed": 0}
    assert (await PipelineUpload.get(alive.id)).status == UploadStatus.PROCESSING
    assert (await PipelineUpload.get(gone.id)).status == UploadStatus.RECEIVED
    assert (await PipelineUpload.get(legacy.id)).status == UploadStatus.RECEIVED


@pytest.mark.asyncio
async def test_sweep_requeues_uploads_whose_instance_stopped_later(upload_db, monkeypatch):
    """At startup the old instance was alive; minutes later it stopped and its uploads go back."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    monkeypatch.setattr(pipeline, "kick_processing", lambda: None)
    monkeypatch.setattr(pipeline, "STALE_SWEEP_SECONDS", 0.01)
    up = await _processing("old-instance", 1)
    await pipeline._recover(PipelineUpload, UploadStatus)
    assert (await PipelineUpload.get(up.id)).status == UploadStatus.PROCESSING
    up.heartbeat_at = datetime.utcnow() - timedelta(minutes=11)  # its heartbeats stopped
    await up.save()
    for _ in range(50):
        await asyncio.sleep(0.01)
        if (await PipelineUpload.get(up.id)).status == UploadStatus.RECEIVED:
            break
    assert (await PipelineUpload.get(up.id)).status == UploadStatus.RECEIVED


@pytest.mark.asyncio
async def test_sweep_runs_while_startup_cleanup_is_still_busy(upload_db, monkeypatch):
    """The startup cleanups can take 30 min; uploads left behind must not wait for them."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    monkeypatch.setattr(pipeline, "kick_processing", lambda: None)
    monkeypatch.setattr(pipeline, "STALE_SWEEP_SECONDS", 0.01)
    cleanup_done = asyncio.Event()

    async def slow_cleanup(*a, **k):
        await cleanup_done.wait()
        return {}

    monkeypatch.setattr(pipeline, "apply_review_retention", slow_cleanup)
    stuck = await _processing("left-by-old-code", None)  # claimed by code without heartbeats
    startup = asyncio.create_task(pipeline.recover_interrupted_uploads(delay=0))
    try:
        for _ in range(50):
            await asyncio.sleep(0.01)
            if (await PipelineUpload.get(stuck.id)).status == UploadStatus.RECEIVED:
                break
        assert (await PipelineUpload.get(stuck.id)).status == UploadStatus.RECEIVED
        assert not startup.done()
    finally:
        cleanup_done.set()
        startup.cancel()


@pytest.mark.asyncio
async def test_running_upload_keeps_its_heartbeat_fresh(upload_db, monkeypatch):
    from app.models.pipeline import PipelineUpload

    monkeypatch.setattr(pipeline, "HEARTBEAT_SECONDS", 0.01)
    beats = []

    async def slow(upload):
        for _ in range(5):
            await asyncio.sleep(0.02)
            beats.append((await PipelineUpload.get(upload.id)).heartbeat_at)
        return {"new_messages": 0}

    async def no_delete(bucket, file_id):
        return None

    async def no_pause():
        return None

    monkeypatch.setattr(pipeline, "_process_claimed", slow)
    monkeypatch.setattr(pipeline, "_delete", no_delete)
    monkeypatch.setattr(pipeline, "pause_reason", no_pause)
    up = await _upload("busy", 1)
    await pipeline._process_one(str(up.id))
    assert beats[0] is not None and beats[-1] > beats[0]


@pytest.mark.asyncio
async def test_idle_worker_releases_matching_processes(monkeypatch):
    """Nothing waiting for a while: the matching processes are stopped, unless a new drain started."""
    from app.services import pipeline as pl
    from app.services import wtb_wts_service as svc

    resets = []
    monkeypatch.setattr(svc, "_reset_parse_pool", lambda: resets.append(1))
    monkeypatch.setattr(pl, "IDLE_RELEASE_SECONDS", 0.01)
    monkeypatch.setattr(pl, "_drain_task", None)
    pl._schedule_idle_release()
    await asyncio.sleep(0.05)
    assert resets == [1]

    # a drain running when the timer fires: nothing is released
    running = asyncio.create_task(asyncio.sleep(1))
    monkeypatch.setattr(pl, "_drain_task", running)
    pl._schedule_idle_release()
    await asyncio.sleep(0.05)
    running.cancel()
    assert resets == [1]
