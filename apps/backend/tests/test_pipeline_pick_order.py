"""Which upload is taken next: never past a "processing" one of the group, and the live-first lane."""
from datetime import datetime, timedelta

import pytest

from app.core.config import settings
from app.models.pipeline import PipelineGroupState, PipelineUpload
from app.services import pipeline, pipeline_multi
from tests.test_pipeline_multi import A, mdb  # noqa: F401  (fixture)


async def _upload(group, minutes_ago, status="received", backfill=False):
    up = PipelineUpload(group_name=group, chat_gridfs_id="x", chat_sha256=f"{group}{minutes_ago}{status}",
                        status=status, backfill=backfill,
                        received_at=datetime.utcnow() - timedelta(minutes=minutes_ago))
    await up.insert()
    return up


@pytest.mark.asyncio
async def test_an_abandoned_processing_upload_is_not_overtaken(mdb):
    await _upload("g1", 120, status="processing")  # its instance is gone, its lease expired
    await _upload("g1", 60)
    other = await _upload("g2", 30)
    assert (await pipeline_multi.next_upload(set(), set(), owner=A)).id == other.id
    assert await pipeline_multi.next_upload({str(other.id)}, set(), owner=A) is None


@pytest.mark.asyncio
async def test_one_process_does_not_overtake_either(mdb, monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_PROCESSES", 1)
    await _upload("g1", 120, status="processing")
    await _upload("g1", 60)
    assert await pipeline._next_upload(set()) is None


@pytest.mark.asyncio
async def test_switched_off_the_oldest_goes_first_and_nothing_changes(mdb, monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_FIRST_MINUTES", 0)
    old = await _upload("g1", 600)
    await _upload("g1", 1)
    assert (await pipeline_multi.next_upload(set(), set(), owner=A)).id == old.id
    assert not (await PipelineUpload.get(old.id)).backfill


@pytest.mark.asyncio
async def test_live_first_takes_the_current_export_and_keeps_the_older_ones_readable(mdb, monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_FIRST_MINUTES", 90)
    watermark = datetime(2026, 1, 1, 10, 0)
    await PipelineGroupState(group_name="g1", last_message_at=watermark).insert()
    older = [await _upload("g1", 600), await _upload("g1", 540)]
    fresh = await _upload("g1", 5)
    elsewhere = await _upload("g2", 700)

    assert (await pipeline_multi.next_upload(set(), set(), owner=A)).id == fresh.id
    for up in older:
        saved = await PipelineUpload.get(up.id)
        assert saved.backfill and saved.processed_from == watermark
    # the rest of the queue: live uploads first, then the set-aside ones newest first
    await pipeline_multi.release_lease("g1", owner=A)
    monkeypatch.setattr(settings, "PIPELINE_PROCESSES", 1)
    assert (await pipeline._next_upload({str(fresh.id)})).id == elsewhere.id
    assert (await pipeline._next_upload({str(fresh.id), str(elsewhere.id)})).id == older[1].id
