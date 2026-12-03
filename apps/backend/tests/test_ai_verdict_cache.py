"""A line verified before is not sent to the AI again (Dec 2026: reposted lists sent 2,000-3,000 rows per
upload to the verification, OpenAI answered with timeouts)."""
import pytest
import pytest_asyncio

from app.services import wtb_wts_service as gen


@pytest_asyncio.fixture
async def vdb(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.core.config import settings
    from app.models.watch import Watch

    await init_beanie(database=AsyncMongoMockClient()["verdict_test"], document_models=[Watch])
    monkeypatch.setattr(gen, "_verdict_index_ready", False)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test")
    sent = []

    async def fake_batches(items, request, label, timeout):
        sent.extend(it["index"] for it in items)
        return [{"index": it["index"], "action": "keep", "ws_code": it["current_ws_code"], "price": it["current_price"],
                 "currency": "HKD", "confidence": 95, "reason": "ok"} for it in items]

    monkeypatch.setattr(gen, "_run_ai_batches", fake_batches)
    return sent


def _item(i, text, ws="5711/1A", price="1,100,000"):
    return {"index": i, "original_text": text, "current_ws_code": ws, "current_price": price,
            "current_currency": "HKD", "candidates": [ws], "brand_hint": "Patek"}


@pytest.mark.asyncio
async def test_a_line_verified_before_comes_from_the_cache(vdb):
    sent = vdb
    idx = {"by_ws_code": {}}
    first = await gen.batch_ai_verify([_item(0, "5711/1A n11 hkd 1.1m"), _item(1, "5712/1R 2024 2.1m", "5712/1R")],
                                      idx, "WTS")
    assert sorted(sent) == [0, 1] and len(first) == 2

    sent.clear()
    again = await gen.batch_ai_verify([_item(7, "5711/1A  N11 HKD 1.1m"),  # same line, other spacing/case
                                       _item(8, "5711/1A n11 hkd 1.1m", price="1,200,000"),  # price changed
                                       _item(9, "5712/1R 2024 2.1m", "5712/1R")], idx, "WTS")
    assert sent == [8]
    assert {v["index"] for v in again} == {7, 8, 9}
    assert next(v for v in again if v["index"] == 7)["action"] == "keep"

    sent.clear()
    await gen.batch_ai_verify([_item(3, "5711/1A n11 hkd 1.1m")], idx, "WTB")  # other mode: own verdict
    assert sent == [3]
