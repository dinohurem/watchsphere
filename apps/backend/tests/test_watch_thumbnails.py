"""Card thumbnails: watches saved with only a full image get the thumbnail upload_image made."""
import httpx
import pytest
import pytest_asyncio

from app.services import thumbnails as th

BUCKET = "https://storage.googleapis.com/b.app"


def test_conventional_thumbnail():
    assert th.conventional_thumbnail(f"{BUCKET}/market/abc.webp") == f"{BUCKET}/market/thumbnails/abc.webp"
    assert th.conventional_thumbnail(f"{BUCKET}/watches/watch_1.jpg") == f"{BUCKET}/watches/thumbnails/watch_1.webp"
    assert th.conventional_thumbnail(f"{BUCKET}/market/thumbnails/abc.webp") is None
    assert th.conventional_thumbnail("https://example.com/market/abc.webp") is None
    assert th.conventional_thumbnail(None) is None


@pytest_asyncio.fixture
async def db():
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.watch import Watch

    client = AsyncMongoMockClient()
    await init_beanie(database=client["thumbs"], document_models=[Watch])
    return client


def _transport(existing: set[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200 if str(request.url) in existing else 404)
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_backfill_links_existing_thumbnails_and_skips_missing(db, monkeypatch):
    from app.models.watch import Watch, WatchStatus

    ok = await Watch(brand="R", model="S", reference="1", ws_code="1", dealer_id="d",
                     status=WatchStatus.ACTIVE, cover_image=f"{BUCKET}/market/a.webp").insert()
    gone = await Watch(brand="R", model="S", reference="2", ws_code="2", dealer_id="d",
                       status=WatchStatus.ACTIVE, cover_image=f"{BUCKET}/market/b.webp").insert()
    has = await Watch(brand="R", model="S", reference="3", ws_code="3", dealer_id="d",
                      status=WatchStatus.ACTIVE, cover_image=f"{BUCKET}/market/c.webp",
                      cover_image_thumbnail="https://x/t.webp").insert()

    real_client = httpx.AsyncClient
    monkeypatch.setattr(th.httpx, "AsyncClient", lambda **kw: real_client(
        transport=_transport({f"{BUCKET}/market/thumbnails/a.webp"})))

    async def no_upload(client, url):
        raise RuntimeError("storage not configured")
    monkeypatch.setattr(th, "_make_thumbnail", no_upload)

    result = await th.backfill_watch_thumbnails()
    assert result == {"missing": 2, "done": 1, "failed": 1}
    assert (await Watch.get(ok.id)).cover_image_thumbnail == f"{BUCKET}/market/thumbnails/a.webp"
    assert (await Watch.get(gone.id)).cover_image_thumbnail is None
    assert (await Watch.get(has.id)).cover_image_thumbnail == "https://x/t.webp"


@pytest.mark.asyncio
async def test_missing_thumbnail_is_made(monkeypatch):
    real_client = httpx.AsyncClient
    made = []

    async def make(client, url):
        made.append(url)
        return f"{BUCKET}/market/thumbnails/new.webp"
    monkeypatch.setattr(th, "_make_thumbnail", make)
    async with real_client(transport=_transport(set())) as client:
        assert await th.resolve_thumbnail(client, f"{BUCKET}/market/new.webp") == f"{BUCKET}/market/thumbnails/new.webp"
    assert made == [f"{BUCKET}/market/new.webp"]
