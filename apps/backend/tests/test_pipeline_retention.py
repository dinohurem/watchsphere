"""The database filled up in Dec 2026: old parsed lines, unreviewed rows and old approval
photos are deleted every few hours. Orders, price history and active orders' photos stay."""
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from bson import ObjectId

from app.services import pipeline

NOW = datetime(2026, 12, 2, 12, 0)


@pytest_asyncio.fixture
async def db(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.order import Order
    from app.models.pipeline import PipelineItem

    client = AsyncMongoMockClient()
    await init_beanie(database=client["retention_test"], document_models=[PipelineItem, Order])
    deleted: list[str] = []

    async def fake_delete(bucket, file_id):
        deleted.append(file_id)
        await client["retention_test"][f"{bucket}.files"].delete_one({"_id": ObjectId(file_id)})

    monkeypatch.setattr(pipeline, "_delete", fake_delete)
    yield client["retention_test"], deleted


def _oid(days_ago: float) -> ObjectId:
    return ObjectId.from_datetime(NOW - timedelta(days=days_ago))


async def _image(db, days_ago: float) -> str:
    _id = ObjectId()
    await db["pipeline_images.files"].insert_one({"_id": _id, "uploadDate": NOW - timedelta(days=days_ago)})
    return str(_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["unsure", "ai_decision"])
async def test_unreviewed_rows_are_kept_three_days(db, kind):
    database, _ = db
    items = database["pipeline_items"]
    await items.insert_many([
        {"_id": "old", "kind": kind, "status": "pending", "created_at": NOW - timedelta(days=4)},
        {"_id": "recent", "kind": kind, "status": "pending", "created_at": NOW - timedelta(days=2)},
    ])

    out = await pipeline.retention_cleanup(NOW)

    assert out["review_items"] == 1
    assert [d["_id"] async for d in items.find()] == ["recent"]


@pytest.mark.asyncio
async def test_old_extracted_listings_go_new_ones_stay(db):
    database, _ = db
    await database["extracted_watch_listings"].insert_many(
        [{"_id": _oid(20)}, {"_id": _oid(8)}, {"_id": _oid(6)}, {"_id": _oid(1)}])

    out = await pipeline.retention_cleanup(NOW)

    assert out["extracted_listings"] == 2
    assert await database["extracted_watch_listings"].count_documents({}) == 2


@pytest.mark.asyncio
async def test_unreviewed_rows_expire_after_three_days_reposted_and_resolved_stay(db):
    database, _ = db
    items = database["pipeline_items"]
    await items.insert_many([
        {"kind": "unsure", "status": "pending", "created_at": NOW - timedelta(days=9),
         "last_seen_at": NOW - timedelta(days=8)},                       # gone
        {"kind": "ai_decision", "status": "pending", "created_at": NOW - timedelta(days=8)},  # gone
        {"kind": "unsure", "status": "pending", "created_at": NOW - timedelta(days=9),
         "last_seen_at": NOW - timedelta(days=1)},                       # reposted: stays
        {"kind": "unsure", "status": "resolved", "created_at": NOW - timedelta(days=9),
         "last_seen_at": NOW - timedelta(days=9)},                       # decided: stays
        {"kind": "not_in_database", "status": "pending", "created_at": NOW - timedelta(days=9),
         "last_seen_at": NOW - timedelta(days=9)},                       # own 30-day expiry
    ])

    out = await pipeline.retention_cleanup(NOW)

    assert out["review_items"] == 2
    assert await items.count_documents({}) == 3


@pytest.mark.asyncio
async def test_old_photos_go_except_those_of_active_orders(db):
    database, deleted = db
    old_free = await _image(database, 12)
    old_active_item = await _image(database, 12)
    old_active_source = await _image(database, 12)
    old_expired_order = await _image(database, 12)
    recent = await _image(database, 2)
    active = ObjectId()
    expired = ObjectId()
    await database["orders"].insert_many([
        {"_id": active, "status": "active", "source_image": f"https://api.example/images/{old_active_source}"},
        {"_id": expired, "status": "expired"},
    ])
    await database["pipeline_items"].insert_many([
        {"kind": "ai_decision", "status": "resolved", "image_id": old_active_item, "order_id": str(active),
         "created_at": NOW},
        {"kind": "ai_decision", "status": "resolved", "image_id": old_expired_order, "order_id": str(expired),
         "created_at": NOW},
        {"kind": "unsure", "status": "resolved", "image_id": old_free, "created_at": NOW},
    ])

    out = await pipeline.retention_cleanup(NOW)

    assert sorted(deleted) == sorted([old_free, old_expired_order])
    assert out["review_images"] == 2
    left = {str(f["_id"]) async for f in database["pipeline_images.files"].find()}
    assert left == {old_active_item, old_active_source, recent}
    # The rows keep their text; the link to the deleted photo is cleared.
    assert await database["pipeline_items"].count_documents({"image_id": old_free}) == 0
    assert await database["pipeline_items"].count_documents({"image_id": old_active_item}) == 1
