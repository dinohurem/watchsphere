"""The catalog index is built once and shared by the runs (Dec 2026: 6-8 s of CPU per run, twice per
upload, was a quarter of the server's CPU); a catalog change or the TTL rebuilds it."""
import pytest
import pytest_asyncio

from app.services import wtb_wts_service as gen


@pytest_asyncio.fixture
async def wdb(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.watch import Watch

    await init_beanie(database=AsyncMongoMockClient()["idx_test"], document_models=[Watch])
    builds = []

    async def fake_build(jsonl_content=None):
        builds.append(1)
        return {"n": len(builds)}

    monkeypatch.setattr(gen, "build_watch_index", fake_build)
    return builds


@pytest.mark.asyncio
async def test_index_is_shared_and_rebuilt_when_the_catalog_changes(wdb, monkeypatch):
    from app.models.watch import Watch

    builds = wdb
    a = await gen.cached_watch_index()
    b = await gen.cached_watch_index()
    assert a is b and len(builds) == 1

    await Watch.get_motor_collection().insert_one({"ws_code": "5711/1A", "brand": "Patek"})
    assert (await gen.cached_watch_index())["n"] == 2

    monkeypatch.setattr(gen, "WATCH_INDEX_TTL_SECONDS", -1)
    assert (await gen.cached_watch_index())["n"] == 3
