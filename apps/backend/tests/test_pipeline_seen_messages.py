"""Reposts are not parsed again (Nov 2026): the same dealer list arrives hourly and in 10-20 groups;
parsing every copy left the queue hours behind. A copy refreshes the dealer's existing offers."""
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from app.services import pipeline
from app.services.parser_rev import PARSER_REV


def test_split_and_key():
    text = ("[25.11.26, 10:00:00] +852 9000 0001: 5711/1A N11 hkd 1.1m\n5712/1R 2024 hkd 2.1m\n"
            "[25.11.26, 10:05:00] +852 9000 0002: ok\n")
    msgs = pipeline.split_messages(text)
    assert [m["sender"] for m in msgs] == ["+852 9000 0001", "+852 9000 0002"]
    assert msgs[0]["body"] == "5711/1A N11 hkd 1.1m\n5712/1R 2024 hkd 2.1m" and len(msgs[0]["lines"]) == 2
    a = pipeline.message_key("+852 9000 0001", "5711/1A  N11 HKD 1.1m\n5712/1R 2024 hkd 2.1m")
    assert a == pipeline.message_key("+85290000001", "5711/1a n11 hkd 1.1m 5712/1r 2024 hkd 2.1m")
    assert a != pipeline.message_key("+852 9000 0003", "5711/1A N11 hkd 1.1m\n5712/1R 2024 hkd 2.1m")
    assert pipeline.message_key("+852 9000 0002", "ok") is None


@pytest_asyncio.fixture
async def sdb(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.order import Order
    from app.models.pipeline import PipelineGroupState, PipelineSeenMessage, PipelineUpload

    client = AsyncMongoMockClient()
    await init_beanie(database=client["seen_test"],
                      document_models=[Order, PipelineUpload, PipelineGroupState, PipelineSeenMessage])
    runs = []
    chats = {}

    async def fake_get(bucket, fid):
        return chats[fid]

    async def admin():
        return type("Admin", (), {"id": "admin"})()

    async def fake_generator(chat_txt, media, group_name, mode, ref, admin_id):
        runs.append((group_name, mode, chat_txt))
        return "run", {}

    async def fake_route(buckets, mode, ctx, media, admin):
        return {"new_order_ids": []}

    async def nothing(*a, **k):
        return None

    import app.api.v1.endpoints.whatsapp as wa
    monkeypatch.setattr(pipeline, "_get", fake_get)
    monkeypatch.setattr(pipeline, "_admin_user", admin)
    monkeypatch.setattr(pipeline, "_run_generator", fake_generator)
    monkeypatch.setattr(pipeline, "route_rows", fake_route)
    monkeypatch.setattr(wa, "dispatch_new_listings_safe", nothing)
    return runs, chats


async def _run(chats, group, text, sha):
    from app.models.pipeline import PipelineUpload

    chats[sha] = text.encode()
    up = PipelineUpload(group_name=group, chat_gridfs_id=sha, chat_sha256=sha, status="processing", backfill=True)
    await up.insert()
    return await pipeline._process_claimed(up)


@pytest.mark.asyncio
async def test_a_repost_in_another_group_is_not_parsed_again_and_refreshes_the_offer(sdb):
    from app.models.order import Order, OrderStatus, OrderType

    runs, chats = sdb
    t1 = datetime(2026, 11, 25, 10, 0)
    msg = "5711/1A N11 hkd 1.1m\n5712/1R 2024 hkd 2.1m"
    await _run(chats, "HK group A", f"[25.11.26, 10:00:00] +852 9000 0001: {msg}\n", "a")
    assert len(runs) == 2  # WTS and WTB

    offer = Order(order_type=OrderType.SELL, brand="Patek", model="M", reference="5712/1R", ws_code="5712/1R",
                  price=2_100_000, currency="HKD", country_code="HK", user_id="admin", whatsapp_phone="+85290000001",
                  source_text="5712/1R 2024 hkd 2.1m", year=2024, created_at=t1, status=OrderStatus.EXPIRED,
                  parser_rev=PARSER_REV)  # imported by the current parser
    await offer.insert()

    stats = await _run(chats, "HK group B", f"[25.11.26, 14:00:00] +852 9000 0001: {msg}\n", "b")
    assert len(runs) == 2 and stats["reposts_skipped"] == 1 and stats["reposts_refreshed_offers"] == 1
    o = await Order.get(offer.id)
    assert o.status == OrderStatus.ACTIVE and o.created_at == datetime(2026, 11, 25, 14, 0)
    assert o.expires_at == datetime(2026, 12, 5, 14, 0)

    # a new message next to the repost: only the new one goes to the generator
    await _run(chats, "HK group C", f"[25.11.26, 15:00:00] +852 9000 0001: {msg}\n"
                                    f"[25.11.26, 15:01:00] +852 9000 0001: 5167A 2024 hkd 420k\n", "c")
    assert len(runs) == 4 and all("5167A" in r[2] and "5711" not in r[2] for r in runs[2:])


@pytest.mark.asyncio
async def test_another_dealer_posting_the_same_text_is_parsed(sdb):
    runs, chats = sdb
    msg = "5711/1A N11 hkd 1.1m\n5712/1R 2024 hkd 2.1m"
    await _run(chats, "G", f"[25.11.26, 10:00:00] +852 9000 0001: {msg}\n", "a")
    await _run(chats, "G2", f"[25.11.26, 10:05:00] +852 9000 0009: {msg}\n", "b")
    assert len(runs) == 4


@pytest.mark.asyncio
async def test_the_same_list_in_two_groups_at_once_is_parsed_once(sdb, monkeypatch):
    """Dec 2026: the Mac mini sends every group within minutes and 8 uploads run side by side; the
    seen-check only knew a message after its run finished, so one list was parsed in every group."""
    import asyncio

    from app.models.order import Order, OrderStatus, OrderType

    from app.core.config import settings

    monkeypatch.setattr(settings, "REPOST_REFRESH_MIN_HOURS", 0)  # minutes apart; the throttle has its own tests
    runs, chats = sdb
    msg = "5711/1A N11 hkd 1.1m\n5712/1R 2024 hkd 2.1m"
    started, release = asyncio.Event(), asyncio.Event()
    real = pipeline._run_generator

    async def slow_generator(chat_txt, media, group_name, mode, ref, admin_id):
        if group_name == "A" and mode == "WTS":
            started.set()
            await release.wait()
            # the offer this run creates
            await Order(order_type=OrderType.SELL, brand="Patek", model="M", reference="5712/1R",
                        ws_code="5712/1R", price=2_100_000, currency="HKD", country_code="HK", user_id="admin",
                        whatsapp_phone="+85290000001", source_text="5712/1R 2024 hkd 2.1m", year=2024,
                        created_at=datetime(2026, 11, 25, 10, 0), status=OrderStatus.ACTIVE,
                        parser_rev=PARSER_REV).insert()
        return await real(chat_txt, media, group_name, mode, ref, admin_id)

    monkeypatch.setattr(pipeline, "_run_generator", slow_generator)
    a = asyncio.create_task(_run(chats, "A", f"[25.11.26, 10:00:00] +852 9000 0001: {msg}\n", "a"))
    await started.wait()
    b = asyncio.create_task(_run(chats, "B", f"[25.11.26, 10:02:00] +852 9000 0001: {msg}\n"
                                             f"[25.11.26, 10:03:00] +852 9000 0001: 5167A 2024 hkd 420k\n", "b"))
    await asyncio.sleep(0.05)
    release.set()
    sa, sb = await asyncio.gather(a, b)

    texts = [r[2] for r in runs]
    assert sum("5711/1A" in t for t in texts) == 2  # A's WTS + WTB only
    assert all("5711" not in r[2] for r in runs if r[0] == "B")
    assert sb["reposts_waited"] == 1 and sb["reposts_refreshed_offers"] == 1
    o = await Order.find_one(Order.whatsapp_phone == "+85290000001")
    assert o.created_at == datetime(2026, 11, 25, 10, 2)  # B's post time
    assert not pipeline._inflight


@pytest.mark.asyncio
async def test_a_message_whose_run_failed_is_parsed_by_the_waiting_upload(sdb, monkeypatch):
    import asyncio

    runs, chats = sdb
    msg = "5711/1A N11 hkd 1.1m\n5712/1R 2024 hkd 2.1m"
    started, release = asyncio.Event(), asyncio.Event()
    real = pipeline._run_generator

    async def failing_generator(chat_txt, media, group_name, mode, ref, admin_id):
        if group_name == "A":
            started.set()
            await release.wait()
            raise RuntimeError("AI down")
        return await real(chat_txt, media, group_name, mode, ref, admin_id)

    monkeypatch.setattr(pipeline, "_run_generator", failing_generator)
    a = asyncio.create_task(_run(chats, "A", f"[25.11.26, 10:00:00] +852 9000 0001: {msg}\n", "a"))
    await started.wait()
    b = asyncio.create_task(_run(chats, "B", f"[25.11.26, 10:02:00] +852 9000 0001: {msg}\n", "b"))
    await asyncio.sleep(0.05)
    release.set()
    ra, rb = await asyncio.gather(a, b, return_exceptions=True)
    assert isinstance(ra, RuntimeError)
    assert [r[0] for r in runs] == ["B", "B"] and "5711/1A" in runs[0][2]
    assert rb["reposts_waited"] == 1 and not pipeline._inflight


@pytest.mark.asyncio
async def test_a_failed_export_is_read_again_after_the_group_moved_on(sdb, monkeypatch):
    """The next hourly export does not hold the failed one's messages and moves the watermark past them:
    the retry still reads them, only them, and leaves the watermark alone."""
    from app.models.pipeline import PipelineGroupState, PipelineUpload

    runs, chats = sdb

    async def no_delete(bucket, fid):
        return None

    async def no_pause():
        return None

    monkeypatch.setattr(pipeline, "_delete", no_delete)
    monkeypatch.setattr(pipeline, "pause_reason", no_pause)
    await PipelineGroupState(group_name="G", last_message_at=datetime(2026, 11, 25, 9, 59)).insert()
    chats["h10"] = (b"[25.11.26, 09:30:00] +852 9000 0001: 5167A 2024 hkd 420k\n"
                    b"[25.11.26, 10:10:00] +852 9000 0001: 5711/1A N11 hkd 1.1m\n")
    chats["h11"] = b"[25.11.26, 11:10:00] +852 9000 0001: 5712/1R 2024 hkd 2.1m\n"
    first = PipelineUpload(group_name="G", chat_gridfs_id="h10", chat_sha256="h10")
    second = PipelineUpload(group_name="G", chat_gridfs_id="h11", chat_sha256="h11")
    await first.insert()
    await second.insert()

    works = pipeline._run_generator

    async def breaks(*a, **k):
        raise RuntimeError("generator down")

    monkeypatch.setattr(pipeline, "_run_generator", breaks)
    await pipeline.process_upload(str(first.id))
    monkeypatch.setattr(pipeline, "_run_generator", works)
    await pipeline.process_upload(str(second.id))
    assert not any("5711/1A" in r[2] for r in runs)

    await pipeline.process_upload(str(first.id))
    again = await PipelineUpload.get(first.id)
    assert again.status.value == "done" and again.new_messages == 1
    assert any("5711/1A" in r[2] for r in runs) and not any("5167A" in r[2] for r in runs)
    state = await PipelineGroupState.find_one({"group_name": "G"})
    assert state.last_message_at == datetime(2026, 11, 25, 11, 10)


@pytest.mark.asyncio
async def test_an_export_whose_file_could_not_be_read_keeps_its_starting_point(sdb, monkeypatch):
    from app.models.pipeline import PipelineGroupState, PipelineUpload

    async def no_pause():
        return None

    monkeypatch.setattr(pipeline, "pause_reason", no_pause)
    mark = datetime(2026, 11, 25, 9, 59)
    await PipelineGroupState(group_name="G", last_message_at=mark).insert()
    up = PipelineUpload(group_name="G", chat_gridfs_id="missing", chat_sha256="m")
    await up.insert()
    await pipeline.process_upload(str(up.id))
    again = await PipelineUpload.get(up.id)
    assert again.status.value == "received" and again.backfill and again.processed_from == mark
