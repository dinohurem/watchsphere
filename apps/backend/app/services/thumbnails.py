"""Card thumbnails for catalogue watches.

Every image uploaded through ``storage.upload_image`` gets a 400 px WebP thumbnail next to it
(``<folder>/thumbnails/<name>.webp``), but the admin forms only saved the full image URL on the
watch. Cards then fell back to the full 1600 px photo (100-180 KB each, ~5 MB per Market page).

``backfill_watch_thumbnails`` links the existing thumbnail (or makes one when it is missing) for
every watch without one; ``thumbnail_loop`` runs it at startup and every few hours, so watches
saved by any path get theirs. ``fill_watch_thumbnail`` does it for one watch while it is saved.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Optional
from urllib.parse import unquote, urlparse

import httpx

logger = logging.getLogger(__name__)

GCS_HOST = "storage.googleapis.com"
BACKFILL_CONCURRENCY = 8
LOOP_SECONDS = 6 * 3600
STARTUP_DELAY_SECONDS = 90

_MISSING = {"$in": [None, ""]}


def conventional_thumbnail(url: Optional[str]) -> Optional[str]:
    """URL where ``upload_image`` stores the thumbnail of a public bucket image, else None."""
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc != GCS_HOST or "/thumbnails/" in parsed.path:
        return None
    parts = parsed.path.lstrip("/").split("/")
    if len(parts) < 3:  # bucket / folder / file
        return None
    folder, name = "/".join(parts[:-1]), parts[-1]
    stem = name.rsplit(".", 1)[0]
    if not stem:
        return None
    return f"https://{GCS_HOST}/{folder}/thumbnails/{stem}.webp"


def _bucket_path(public_url: str) -> str:
    """'https://storage.googleapis.com/<bucket>/a/b.webp' -> 'a/b.webp'."""
    return unquote(urlparse(public_url).path.lstrip("/").split("/", 1)[1])


async def _make_thumbnail(client: httpx.AsyncClient, url: str) -> Optional[str]:
    """Download ``url``, shrink it and upload the thumbnail; returns its public URL."""
    from app.core.firebase import get_storage_bucket
    from app.services.storage import create_thumbnail

    resp = await client.get(url)
    if resp.status_code != 200 or not resp.content:
        return None
    data = await asyncio.to_thread(create_thumbnail, resp.content)
    target = conventional_thumbnail(url)
    path = (_bucket_path(target) if target
            else f"market/thumbnails/{hashlib.sha1(url.encode()).hexdigest()}.webp")
    bucket = get_storage_bucket()

    def upload() -> str:
        blob = bucket.blob(path)
        blob.upload_from_string(data, content_type="image/webp")
        blob.make_public()
        return blob.public_url

    return await asyncio.to_thread(upload)


async def resolve_thumbnail(client: httpx.AsyncClient, url: Optional[str]) -> Optional[str]:
    """Thumbnail URL for an image: the stored one when it exists, else a new one."""
    if not url:
        return None
    target = conventional_thumbnail(url)
    if target:
        try:
            head = await client.head(target)
            if head.status_code == 200:
                return target
        except httpx.HTTPError:
            pass
    try:
        return await _make_thumbnail(client, url)
    except Exception as exc:  # storage not configured, image unreadable, network
        logger.warning("thumbnail for %s not made: %s", url, exc)
        return None


async def fill_watch_thumbnail(watch) -> None:
    """Set ``cover_image_thumbnail`` for the watch's current cover image (not saved here)."""
    cover = watch.cover_image or (watch.images[0] if watch.images else None)
    if not cover:
        watch.cover_image_thumbnail = None
        return
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        watch.cover_image_thumbnail = await resolve_thumbnail(client, cover)


async def backfill_watch_thumbnails(limit: Optional[int] = None) -> dict:
    """Link or make thumbnails for every watch with an image but no thumbnail."""
    from app.models.watch import Watch

    col = Watch.get_motor_collection()
    query = {"cover_image": {"$nin": [None, ""]}, "cover_image_thumbnail": _MISSING}
    cursor = col.find(query, {"cover_image": 1})
    if limit:
        cursor = cursor.limit(limit)
    docs = await cursor.to_list(length=None)
    done = failed = 0
    sem = asyncio.Semaphore(BACKFILL_CONCURRENCY)

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        async def one(doc: dict) -> None:
            nonlocal done, failed
            async with sem:
                thumb = await resolve_thumbnail(client, doc["cover_image"])
                if not thumb:
                    failed += 1
                    return
                # Only if the cover is still the same image (an admin may have changed it).
                await col.update_one(
                    {"_id": doc["_id"], "cover_image": doc["cover_image"],
                     "cover_image_thumbnail": _MISSING},
                    {"$set": {"cover_image_thumbnail": thumb}},
                )
                done += 1

        await asyncio.gather(*(one(d) for d in docs))
    if docs:
        logger.info("thumbnails: %d linked or made, %d failed (of %d)", done, failed, len(docs))
    return {"missing": len(docs), "done": done, "failed": failed}


async def thumbnail_loop() -> None:
    await asyncio.sleep(STARTUP_DELAY_SECONDS)
    while True:
        try:
            await backfill_watch_thumbnails()
        except Exception as exc:
            logger.warning("thumbnails: backfill failed: %s", exc)
        await asyncio.sleep(LOOP_SECONDS)
