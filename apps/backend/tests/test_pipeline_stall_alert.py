"""Exports arrive but no order is created: the admins get one email, with the reason."""
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from app.services import ai_credit, pipeline, pipeline_alert

NOW = datetime(2026, 11, 24, 12, 0)


@pytest_asyncio.fixture
async def db(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.order import Order
    from app.models.pipeline import PipelineReportState, PipelineUpload
    from app.models.user import User

    client = AsyncMongoMockClient()
    await init_beanie(database=client["stall_test"],
                      document_models=[PipelineUpload, PipelineReportState, Order, User])
    ai_credit.reset()

    sent: list[str] = []

    async def fake_send(lines):
        sent.append("\n".join(lines))
        return 1

    monkeypatch.setattr(pipeline_alert, "_send", fake_send)

    async def no_db_limit():
        return f"AI provider {ai_credit.provider()} is out of credit" if ai_credit.is_exhausted() else None

    monkeypatch.setattr(pipeline, "pause_reason", no_db_limit)
    yield client, sent
    ai_credit.reset()


async def _upload(received_at, status="received", error=None):
    await pipeline_alert_coll("pipeline_uploads").insert_one({
        "group_name": "HK", "status": status, "attempts": 0, "error": error,
        "received_at": received_at, "run_ids": {}, "stats": {},
    })


def pipeline_alert_coll(name):
    from app.models.pipeline import PipelineUpload

    return PipelineUpload.get_motor_collection().database[name]


async def _order(first_seen_at, phone="+85212345678"):
    await pipeline_alert_coll("orders").insert_one({"first_seen_at": first_seen_at, "whatsapp_phone": phone})


@pytest.mark.asyncio
async def test_uploads_without_orders_send_one_alert_with_the_reason(db):
    _, sent = db
    await _order(NOW - timedelta(hours=30))
    await _upload(NOW - timedelta(minutes=30), error="Waiting: AI provider openai is out of credit")
    ai_credit.mark_exhausted("openai")

    result = await pipeline_alert.check_and_alert(NOW)

    assert result == {"stalled": True, "sent_to": 1}
    assert "Processing is paused: AI provider openai is out of credit" in sent[0]
    assert "Uploads waiting to be processed: 1" in sent[0]

    # Still stuck an hour later: no second email inside the repeat interval.
    assert (await pipeline_alert.check_and_alert(NOW + timedelta(hours=1)))["sent_to"] == 0
    # After the repeat interval it reminds again (the Mac mini keeps uploading).
    await _upload(NOW + timedelta(hours=5, minutes=30))
    assert (await pipeline_alert.check_and_alert(NOW + timedelta(hours=6)))["sent_to"] == 1
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_recent_order_means_no_alert(db):
    _, sent = db
    await _order(NOW - timedelta(minutes=50))
    await _upload(NOW - timedelta(minutes=10), status="done")

    assert (await pipeline_alert.check_and_alert(NOW))["stalled"] is False
    assert sent == []


@pytest.mark.asyncio
async def test_a_quiet_spell_shorter_than_the_no_upload_limit_is_no_alert(db):
    """No export in the last 2 h but one 2.5 h ago: below PIPELINE_NO_UPLOAD_ALERT_HOURS (3)."""
    _, sent = db
    await _order(NOW - timedelta(hours=30))
    await _upload(NOW - timedelta(hours=2, minutes=30), status="done")

    assert (await pipeline_alert.check_and_alert(NOW))["stalled"] is False
    assert sent == []


@pytest.mark.asyncio
async def test_manual_orders_do_not_count_as_pipeline_output(db):
    _, sent = db
    await _order(NOW - timedelta(hours=30))
    await _order(NOW - timedelta(minutes=5), phone=None)  # created in the app by a user
    await _upload(NOW - timedelta(minutes=30))

    assert (await pipeline_alert.check_and_alert(NOW))["stalled"] is True


@pytest.mark.asyncio
async def test_recovery_clears_the_state_so_the_next_stall_alerts_at_once(db):
    _, sent = db
    await _order(NOW - timedelta(hours=30))
    await _upload(NOW - timedelta(minutes=30))
    await pipeline_alert.check_and_alert(NOW)

    await _order(NOW + timedelta(minutes=20))
    assert (await pipeline_alert.check_and_alert(NOW + timedelta(minutes=30)))["stalled"] is False

    # Stuck again three hours later: alerts without waiting for the 6 h repeat.
    await _upload(NOW + timedelta(hours=3))
    assert (await pipeline_alert.check_and_alert(NOW + timedelta(hours=3, minutes=1)))["sent_to"] == 1
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_disabled_with_zero_hours(db):
    await _order(NOW - timedelta(hours=30))
    await _upload(NOW - timedelta(minutes=30))
    status = await pipeline_alert.pipeline_status(NOW, hours=0)
    assert pipeline_alert.is_stalled(status) is False


@pytest.mark.asyncio
async def test_no_export_for_hours_alerts_even_without_waiting_uploads(db):
    """28 Nov - 2 Dec 2026: the Mac mini sent nothing for 4.5 days and nobody was told."""
    _, sent = db
    await _order(NOW - timedelta(hours=5))
    await _upload(NOW - timedelta(hours=5), status="done")

    result = await pipeline_alert.check_and_alert(NOW)

    assert result == {"stalled": True, "sent_to": 1}
    assert "No export received from the Mac mini since" in sent[0]


@pytest.mark.asyncio
async def test_recent_export_is_not_a_missing_export(db):
    _, sent = db
    await _order(NOW - timedelta(minutes=10))
    await _upload(NOW - timedelta(hours=1), status="done")

    status = await pipeline_alert.pipeline_status(NOW)

    assert pipeline_alert.no_uploads(status) is False
    assert pipeline_alert.is_stalled(status) is False
    assert status["last_upload_at"] == NOW - timedelta(hours=1)


@pytest.mark.asyncio
async def test_queue_hours_behind_alerts_although_orders_are_created(db):
    """8 Dec 2026: one of eight workers was left; orders were still created, the queue was 9 h behind."""
    _, sent = db
    await _upload(NOW - timedelta(hours=9))
    await _upload(NOW - timedelta(minutes=5), status="processing")
    await _order(NOW - timedelta(minutes=3))
    out = await pipeline_alert.check_and_alert(NOW)
    assert out["stalled"] is True and len(sent) == 1
    assert "Processing is behind" in sent[0] and "1 of" in sent[0]


@pytest.mark.asyncio
async def test_a_short_queue_or_waiting_backfills_do_not_alert(db):
    _, sent = db
    await _upload(NOW - timedelta(minutes=50))
    await pipeline_alert_coll("pipeline_uploads").insert_one({
        "group_name": "old", "status": "received", "attempts": 0, "backfill": True,
        "received_at": NOW - timedelta(days=3), "run_ids": {}, "stats": {}})
    await _order(NOW - timedelta(minutes=3))
    out = await pipeline_alert.check_and_alert(NOW)
    assert out["stalled"] is False and sent == []
