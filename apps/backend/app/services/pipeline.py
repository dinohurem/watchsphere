"""Automatic generator pipeline: Mac mini → server → app (generator spec §1).

Flow per upload (one group's ``_chat.txt`` + ``<group>_Medien.zip``):

1. ``store_upload`` writes both files to GridFS *before* the endpoint answers, so
   the Mac mini only deletes its copy once the server holds it durably.
2. ``process_upload`` keeps only messages newer than the group's watermark (the
   Mac mini sends hourly exports of the newest messages; a full export works the
   same way), runs the generator for WTS and WTB, and routes the rows:
   - matched / matched_via_image → imported (``match_method`` exact / image)
   - needs_review → Claude review: sure → imported (``match_method="ai"``) and
     listed on the "AI decisions" tab; unsure → "Unsure" tab
   - not_in_database → archive (source of "New watches" suggestions)
   - discarded / aftermarket / no phone number → "Discarded" (TTL 30 days)
3. Reposts only refresh the existing order; ``dispatch_new_listings`` runs once
   per upload with the really-new order ids.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import time
import zipfile
from datetime import datetime, timedelta
from typing import Any, Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorGridFSBucket
from beanie.odm.bulk import BulkWriter
from pymongo import UpdateOne

from app.services import covered_reads, pipeline_multi

logger = logging.getLogger(__name__)

DISCARD_TTL_DAYS = 30
# A not-in-database row nobody has reposted for this long is no longer a useful
# new-watch suggestion.
NOT_IN_DATABASE_TTL_DAYS = 30
# 16/17 Nov 2026: both AI accounts were out of credit and every needs-review row
# went to the Unsure tab with this reason, never reviewed. Removed at startup.
OUTAGE_REASON = "AI review unavailable"
OUTAGE_START = datetime(2026, 11, 16, 18, 0)
OUTAGE_END = datetime(2026, 11, 18, 12, 0)
MODES = ("WTS", "WTB")
UPLOAD_BUCKET = "pipeline_uploads"
IMAGE_BUCKET = "pipeline_images"
MAX_ATTEMPTS = 3
FIRST_RUN_DAYS = 4  # a group without a watermark starts this far back, not at its whole history

# Uploads are processed a few at a time (``PIPELINE_WORKERS``), never two of the
# same group at once: a group's watermark and its reposts must be handled in order.
# Each run holds the chat, the media and the generator state in memory and calls
# the AI models; running a whole Mac mini batch at once (~60 groups) made the
# server too slow to answer new uploads, the Mac mini re-sent them, and the
# instance ran out of memory.
_slots: dict = {}  # event loop → Semaphore(PIPELINE_WORKERS)
_group_locks: dict = {}  # (event loop, group) → Lock
_active_groups: set[str] = set()
_drain_task: Optional[asyncio.Task] = None


class _Claim:
    """A message one worker is parsing right now; others wait for ``done`` instead of parsing it too."""

    def __init__(self) -> None:
        self.done = asyncio.Event()
        self.ok = False


_inflight: dict[str, _Claim] = {}  # message key -> the run parsing it
# Uploads this instance is processing right now. Startup recovery must not requeue them: it runs
# after the startup cleanups, which took 31 min once, and requeued 14 running uploads (Dec 2026).
_claimed_here: set[str] = set()
# A worker waits at most this long for another run to finish a message; then it parses it itself.
INFLIGHT_WAIT_SECONDS = 30 * 60
# A restarted instance waits this long before taking over interrupted uploads, so
# an old instance still finishing during a deploy is not processed twice.
RECOVERY_DELAY_SECONDS = 30
# A deploy starts the new instance before the old one stops; the old one's running uploads stayed
# "processing" until the next restart (8 stuck after the 3 Dec 2026 deploy). Running uploads write a
# heartbeat; ones without a recent heartbeat are requeued at startup and then every few minutes.
HEARTBEAT_SECONDS = 60
STALE_AFTER_SECONDS = 10 * 60
STALE_SWEEP_SECONDS = 5 * 60
_sweep_task: Optional[asyncio.Task] = None
RECOVERY_RETRIES = 10
RECOVERY_RETRY_SECONDS = 60
# While processing is paused (AI out of credit, database nearly full) the worker
# looks again this often.
PAUSE_RETRY_SECONDS = 10 * 60
# One upload may run this long. Its heartbeat keeps beating while it hangs, so nothing else would
# ever free its worker (normal runs take 1-8 min, the slowest seen 16). It is queued again like any
# failed upload (``_queue_again``), up to MAX_ATTEMPTS.
UPLOAD_TIMEOUT_SECONDS = 45 * 60
_retry_task: Optional[asyncio.Task] = None


class ProcessingPaused(Exception):
    """Processing this upload now would store degraded or too much data; it stays
    queued (its attempt is not counted) and the worker tries again later."""

# Same header formats the generator understands (iOS bracket, Android, German).
_HEADER_PATTERNS = [
    re.compile(r'^\[(\d{1,2}[./]\d{1,2}[./]\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\]\s*[^:]+:'),
    re.compile(r'^(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*-\s*[^:]+:'),
    re.compile(r'^(\d{1,2}\.\d{1,2}\.\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*-\s*[^:]+:'),
]
_INVISIBLE = re.compile('[‎‏‪-‮⁦-⁩﻿]')
_ATTACHED_RE = re.compile(r'<attached:\s*([^>]+?)\s*>|(\S+\.(?:jpe?g|png|webp|heic))\s*\((?:file attached|Datei angehängt)\)', re.I)


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #

def parse_header_timestamp(line: str) -> Optional[datetime]:
    clean = _INVISIBLE.sub('', line).replace('\xa0', ' ').replace(' ', ' ').strip()
    for pattern in _HEADER_PATTERNS:
        m = pattern.match(clean)
        if not m:
            continue
        date_str = m.group(1).replace('/', '.')
        time_str = m.group(2)
        for fmt in ("%d.%m.%y %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%d.%m.%y %H:%M", "%d.%m.%Y %H:%M"):
            try:
                return datetime.strptime(f"{date_str} {time_str}", fmt)
            except ValueError:
                continue
    return None


def filter_new_messages(chat_txt: str, after: Optional[datetime]) -> dict:
    """Keep only messages strictly newer than ``after``.

    Continuation lines stay with their message. Returns
    {"text", "count", "first", "last", "attachments"}.
    """
    kept: list[str] = []
    count = 0
    first = last = None
    keep_current = False
    attachments: list[str] = []
    for line in chat_txt.splitlines():
        ts = parse_header_timestamp(line)
        if ts is not None:
            keep_current = after is None or ts > after
            if keep_current:
                count += 1
                first = first or ts
                last = ts if (last is None or ts > last) else last
        if keep_current:
            kept.append(line)
            for m in _ATTACHED_RE.finditer(line):
                name = (m.group(1) or m.group(2) or "").strip()
                if name:
                    attachments.append(name)
    return {
        "text": "\n".join(kept) + ("\n" if kept else ""),
        "count": count,
        "first": first,
        "last": last,
        "attachments": attachments,
    }


SEEN_DAYS = 10            # an offer lives 10 days (WTS) after its last post
SEEN_MIN_CHARS = 15       # "ok", "pm", "?" are never worth remembering
_SENDER_RE = re.compile(r'^\[[^\]]+\]\s*([^:]+):\s?(.*)$|^\d{1,2}[./]\d{1,2}[./]\d{2,4},\s*[\d:]+\s*-\s*([^:]+):\s?(.*)$')


def split_messages(text: str) -> list[dict]:
    """[{"ts", "sender", "body", "lines"}] of an export text (continuation lines stay with
    their message)."""
    out: list[dict] = []
    for line in text.splitlines():
        ts = parse_header_timestamp(line)
        if ts is not None:
            clean = _INVISIBLE.sub('', line).replace('\xa0', ' ').strip()
            m = _SENDER_RE.match(clean)
            sender = ((m.group(1) or m.group(3)) if m else "").strip()
            body = ((m.group(2) or m.group(4)) if m else "") or ""
            out.append({"ts": ts, "sender": sender, "body": [body], "lines": [line]})
        elif out:
            out[-1]["body"].append(line)
            out[-1]["lines"].append(line)
    for msg in out:
        msg["body"] = "\n".join(msg["body"]).strip()
    return out


def message_key(sender: str, body: str) -> Optional[str]:
    """Same dealer + same text (spacing, case and invisible characters ignored); None for
    messages too short to be a listing."""
    tk = text_key(body)
    if len(tk) < SEEN_MIN_CHARS or not sender:
        return None
    who = re.sub(r"[^\d+]", "", sender) or sender.strip().lower()
    return hashlib.sha1(f"{who}|{tk}".encode("utf-8")).hexdigest()


def text_key(text: Optional[str]) -> str:
    """Grouping key for identical texts on the Unsure tab."""
    t = _INVISIBLE.sub('', (text or "")).lower()
    t = re.sub(r'[\s ]+', ' ', t)
    return t.strip()


def row_meta(row: dict) -> dict:
    meta = row.get("_meta")
    return meta if isinstance(meta, dict) else {}


def row_phone(row: dict) -> str:
    return (row.get("Nummer") or row.get("nummer") or row_meta(row).get("sender_phone") or "").strip()


def row_source_text(row: dict) -> str:
    return (
        row_meta(row).get("source_text")
        or row.get("Original Text")
        or row.get("_original_content")
        or ""
    )


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

def _bucket(name: str) -> AsyncIOMotorGridFSBucket:
    from app.models.order import Order

    return AsyncIOMotorGridFSBucket(Order.get_motor_collection().database, bucket_name=name)


# Files live in Firebase Storage (private objects, id "fb:<path>"), not in MongoDB: the hourly
# exports' media zips (~5 MB each, ~65 an hour) filled the 5 GB Atlas plan, which paused
# processing and left whole groups (all of WDG) unprocessed (Nov 2026). Ids without the prefix
# are GridFS files from before; they are still read and deleted. Without Firebase (tests, local
# development) files go to GridFS as before.
FIREBASE_PREFIX = "fb:"


def _firebase_bucket():
    from app.core.config import settings

    if not settings.PIPELINE_FILES_IN_FIREBASE:
        return None
    try:
        from app.core.firebase import get_storage_bucket
        return get_storage_bucket()
    except Exception as exc:
        logger.warning("pipeline: Firebase Storage unavailable, files stay in MongoDB: %s", exc)
        return None


async def _fb_put(fb, path: str, data: bytes, content_type: str) -> str:
    def up():
        fb.blob(path).upload_from_string(data, content_type=content_type)
    await asyncio.to_thread(up)
    return FIREBASE_PREFIX + path


async def _put(bucket: str, data: bytes, filename: str, metadata: Optional[dict] = None) -> str:
    fb = _firebase_bucket()
    if fb is not None:
        safe = re.sub(r"[^\w.\-]+", "_", filename)[-120:]
        path = f"pipeline/{bucket}/{datetime.utcnow():%Y-%m-%d}/{ObjectId()}-{safe}"
        try:
            return await _fb_put(fb, path, data, _content_type(filename))
        except Exception as exc:
            logger.error("pipeline: Firebase upload of %s failed, stored in MongoDB: %s", filename, exc)
    file_id = await _bucket(bucket).upload_from_stream(filename, data, metadata=metadata or {})
    return str(file_id)


async def _get(bucket: str, file_id: str) -> bytes:
    if str(file_id).startswith(FIREBASE_PREFIX):
        fb = _firebase_bucket()
        if fb is None:
            raise RuntimeError("Firebase Storage is not configured")
        path = file_id[len(FIREBASE_PREFIX):]
        return await asyncio.to_thread(lambda: fb.blob(path).download_as_bytes())
    stream = await _bucket(bucket).open_download_stream(ObjectId(file_id))
    return await stream.read()


async def _delete(bucket: str, file_id: Optional[str]) -> None:
    if not file_id:
        return
    try:
        if str(file_id).startswith(FIREBASE_PREFIX):
            fb = _firebase_bucket()
            if fb is not None:
                path = file_id[len(FIREBASE_PREFIX):]
                await asyncio.to_thread(lambda: fb.blob(path).delete())
            return
        await _bucket(bucket).delete(ObjectId(file_id))
    except Exception as exc:
        logger.debug("pipeline: delete %s/%s failed: %s", bucket, file_id, exc)


def _content_type(name: str) -> str:
    n = (name or "").lower()
    if n.endswith(".png"):
        return "image/png"
    if n.endswith(".webp"):
        return "image/webp"
    if n.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if n.endswith(".zip"):
        return "application/zip"
    if n.endswith(".txt"):
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


async def get_image(image_id: str) -> tuple[bytes, str]:
    if str(image_id).startswith(FIREBASE_PREFIX):
        return await _get(IMAGE_BUCKET, image_id), _content_type(image_id)
    stream = await _bucket(IMAGE_BUCKET).open_download_stream(ObjectId(image_id))
    data = await stream.read()
    return data, _content_type(stream.filename or "")


async def move_queued_files_to_storage() -> dict:
    """Move the files of uploads still waiting (received / failed) from MongoDB to
    Firebase Storage. A GridFS file is deleted only after its copy is stored. Safe to run again."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    moved = failed = freed = 0
    fb = _firebase_bucket()
    if fb is None:
        return {"moved": 0, "failed": 0, "freed_mb": 0, "skipped": "Firebase Storage not configured"}
    waiting = [UploadStatus.RECEIVED.value, UploadStatus.FAILED.value]  # never one a worker is reading
    async for up in PipelineUpload.find({"status": {"$in": waiting}}):
        changed = {}
        for field, name in (("chat_gridfs_id", "_chat.txt"), ("media_gridfs_id", "_Medien.zip")):
            fid = getattr(up, field)
            if not fid or str(fid).startswith(FIREBASE_PREFIX):
                continue
            try:
                data = await _get(UPLOAD_BUCKET, fid)
                safe = re.sub(r"[^\w.\-]+", "_", f"{up.group_name}{name}")[-120:]
                path = f"pipeline/{UPLOAD_BUCKET}/moved/{ObjectId()}-{safe}"
                changed[field] = await _fb_put(fb, path, data, _content_type(name))
                freed += len(data)
            except Exception as exc:
                failed += 1
                logger.error("pipeline: moving %s of upload %s failed: %s", field, up.id, exc)
        if changed:
            old = {f: getattr(up, f) for f in changed}
            # only switch an upload nobody has picked up meanwhile; the GridFS copy goes after the switch
            res = await PipelineUpload.get_motor_collection().update_one(
                {"_id": up.id, **{f: old[f] for f in changed}}, {"$set": changed})
            if res.modified_count:
                for f in changed:
                    await _delete(UPLOAD_BUCKET, old[f])
                moved += 1
            else:
                for f, new_id in changed.items():
                    await _delete(UPLOAD_BUCKET, new_id)
    logger.info("pipeline: moved files of %d waiting uploads to Firebase Storage (%.0f MiB)", moved, freed / 2**20)
    return {"moved": moved, "failed": failed, "freed_mb": round(freed / 2**20)}


async def store_upload(group_name: str, chat_bytes: bytes, media_bytes: Optional[bytes],
                       backfill: bool = False):
    """Durably store one export. Returns (PipelineUpload, duplicate): the existing
    upload when the identical chat file for this group is queued or was processed.

    ``backfill``: the export holds messages the group's watermark already passed
    (re-sent after it was lost); all of them are processed. An identical file of
    an upload that was superseded (dropped unprocessed, until Nov 2026 the server
    assumed every export held the whole history) is a backfill on its own."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    sha = hashlib.sha256(chat_bytes).hexdigest()
    same = {"group_name": group_name, "chat_sha256": sha}
    existing = await PipelineUpload.find_one({
        **same,
        "status": {"$in": [UploadStatus.DONE.value, UploadStatus.RECEIVED.value, UploadStatus.PROCESSING.value]},
        "stats.superseded_by": {"$exists": False},
    })
    if existing:
        return existing, True
    if not backfill and await PipelineUpload.find_one({**same, "stats.superseded_by": {"$exists": True}}):
        backfill = True

    if media_bytes:
        # The export's ZIP holds the media of the group's whole history. Keep only the
        # files attached to messages newer than the watermark: processing never reads
        # the rest, and storing it filled the database. An older watermark (an earlier
        # upload not processed yet) only keeps more files, never fewer.
        from app.models.pipeline import PipelineGroupState

        state = await PipelineGroupState.find_one({"group_name": group_name})
        watermark = None if backfill or not state else state.last_message_at
        # Parsing the chat and rebuilding the ZIP is CPU work on tens of MB. Off the
        # event loop, so the server keeps answering other uploads meanwhile.
        wanted, slim = await asyncio.to_thread(
            _slim_for_watermark, chat_bytes, media_bytes, watermark)
        logger.info("pipeline: %s media zip %d → %d bytes (%d attachment(s) kept)",
                    group_name, len(media_bytes), len(slim or b""), len(wanted))
        media_bytes = slim

    chat_id = await _put(UPLOAD_BUCKET, chat_bytes, f"{group_name}/_chat.txt", {"group": group_name})
    media_id = None
    if media_bytes:
        media_id = await _put(UPLOAD_BUCKET, media_bytes, f"{group_name}/{group_name}_Medien.zip", {"group": group_name})
    upload = PipelineUpload(
        group_name=group_name,
        chat_gridfs_id=chat_id,
        media_gridfs_id=media_id,
        chat_sha256=sha,
        chat_bytes=len(chat_bytes),
        media_bytes=len(media_bytes or b""),
        backfill=backfill,
    )
    await upload.insert()
    return upload, False


def _slim_for_watermark(chat_bytes: bytes, media_bytes: bytes, watermark: Optional[datetime]):
    wanted = filter_new_messages(chat_bytes.decode("utf-8", errors="replace"), watermark)["attachments"]
    return wanted, slim_media_zip(media_bytes, wanted)


def slim_media_zip(zip_bytes: Optional[bytes], wanted: list[str]) -> Optional[bytes]:
    """Rebuild the media ZIP with only the ``wanted`` files (matched by base name,
    case-insensitive). None when nothing is wanted or found. An unreadable ZIP is
    kept as-is so nothing is lost."""
    if not zip_bytes or not wanted:
        return None
    files = _extract_media(zip_bytes, wanted)
    if not files:
        try:
            zipfile.ZipFile(io.BytesIO(zip_bytes)).close()
        except zipfile.BadZipFile:
            return zip_bytes
        return None
    out = io.BytesIO()
    # Photos are already compressed; storing avoids recompressing them for nothing.
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return out.getvalue()


def _extract_media(zip_bytes: Optional[bytes], wanted: list[str]) -> dict[str, bytes]:
    if not zip_bytes or not wanted:
        return {}
    wanted_set = {w.lower() for w in wanted}
    out: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            for info in zf.infolist():
                base = info.filename.rsplit("/", 1)[-1]
                if base.lower() in wanted_set and not info.is_dir():
                    out[base] = zf.read(info)
    except zipfile.BadZipFile:
        logger.warning("pipeline: media zip is not a valid zip")
    return out


# --------------------------------------------------------------------------- #
# Processing
# --------------------------------------------------------------------------- #

async def _admin_user():
    from app.models.user import User, UserRole

    return await User.find_one({"role": UserRole.ADMIN.value})


async def _save_image(media: dict[str, bytes], image_file: Optional[str], cache: dict) -> Optional[str]:
    if not image_file:
        return None
    if image_file in cache:
        return cache[image_file]
    data = media.get(image_file) or media.get(image_file.rsplit("/", 1)[-1])
    image_id = await _put(IMAGE_BUCKET, data, image_file) if data else None
    cache[image_file] = image_id
    return image_id


def image_url(image_id: Optional[str]) -> Optional[str]:
    return f"/api/v1/approval/images/{image_id}" if image_id else None


async def suggest_alias(alias: Optional[str], ws_code: Optional[str], example: Optional[str]) -> None:
    """Record a spelling the AI used; an admin approves it on the approval page."""
    await suggest_aliases([(alias, ws_code, example)])


async def suggest_aliases(suggestions: list[tuple]) -> None:
    """``suggest_alias`` for many (alias, ws_code, example) at once: the watches and the stored
    suggestions are read together, the changes written together. Same outcome as calling
    ``suggest_alias`` for each in order (a spelling used twice in the batch counts twice)."""
    from app.models.pipeline import AliasSuggestion, AliasStatus
    from app.models.watch import Watch

    todo = []
    for alias, ws_code, example in suggestions:
        alias = (alias or "").strip()
        if not alias or not ws_code or len(alias) > 80:
            continue
        todo.append((alias, re.sub(r'\s+', ' ', alias.lower()), ws_code, example))
    if not todo:
        return
    codes = sorted({t[2] for t in todo})
    known: dict[str, set] = {}  # ws_code -> aliases of the watch with that code
    async for w in Watch.get_motor_collection().find({"ws_code": {"$in": codes}}, {"ws_code": 1, "aliases": 1}).sort("_id", 1):
        known.setdefault(w["ws_code"], {a.strip().lower() for a in (w.get("aliases") or [])})
    stored: dict[tuple, Any] = {}
    for found in await AliasSuggestion.find({"alias_key": {"$in": sorted({t[1] for t in todo})},
                                             "ws_code": {"$in": codes}}).to_list():
        stored.setdefault((found.alias_key, found.ws_code), found)
    changed: dict[tuple, Any] = {}
    created: dict[tuple, Any] = {}
    for alias, key, ws_code, example in todo:
        if key in known.get(ws_code, ()):
            continue
        existing = stored.get((key, ws_code))
        if existing:
            if existing.status == AliasStatus.PENDING:
                existing.hits += 1
                if example and example not in existing.examples and len(existing.examples) < 5:
                    existing.examples.append(example[:500])
                if (key, ws_code) not in created:
                    changed[(key, ws_code)] = existing
            continue
        doc = AliasSuggestion(alias=alias, alias_key=key, ws_code=ws_code,
                              examples=[example[:500]] if example else [])
        stored[(key, ws_code)] = created[(key, ws_code)] = doc
    if created:
        await AliasSuggestion.insert_many(list(created.values()))
    if changed:
        writer = BulkWriter()
        for doc in changed.values():
            await doc.save(bulk_writer=writer)
        await writer.commit()


def _parse_ts(value) -> Optional[datetime]:
    """Generator rows carry the message time as an ISO string after the JSON round-trip."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _item_base(row: dict, mode: str, ctx: dict) -> dict:
    meta = row_meta(row)
    text = row_source_text(row)
    return {
        "mode": mode,
        "group_name": ctx.get("group_name") or meta.get("group_name"),
        "upload_id": ctx.get("upload_id"),
        "run_id": ctx.get("run_id"),
        "source_text": text,
        "text_key": text_key(text),
        "sender_phone": row_phone(row) or None,
        "message_at": _parse_ts(meta.get("timestamp")),
        "row": {k: v for k, v in row.items() if not str(k).startswith("_")},
        "candidates": list(meta.get("candidates") or [])[:5],
    }


def not_in_database_expiry(now: Optional[datetime] = None) -> datetime:
    return (now or datetime.utcnow()) + timedelta(days=NOT_IN_DATABASE_TTL_DAYS)


def _repost_filter(kind, data: dict) -> dict:
    """Matches the waiting item a repost of this row belongs to."""
    from app.models.pipeline import ReviewKind, ReviewStatus

    f = {
        "kind": kind.value, "text_key": data.get("text_key"), "mode": data.get("mode"),
        "sender_phone": data.get("sender_phone"), "group_name": data.get("group_name"),
    }
    if kind != ReviewKind.DISCARDED:  # discarded items are resolved from the start
        f["status"] = ReviewStatus.PENDING.value
    return f


async def _existing_repost_targets(kind, keys: dict[tuple, dict]) -> dict[tuple, Any]:
    """For each repost key, the id of the newest waiting item it belongs to (what the per-row
    ``find_one_and_update(sort created_at desc)`` used to pick), read for all keys at once."""
    from app.models.pipeline import PipelineItem

    coll = PipelineItem.get_motor_collection()
    wanted = {}  # (text_key, mode, sender_phone, group_name) -> repost key
    for key, f in keys.items():
        wanted[(f["text_key"], f["mode"], f["sender_phone"], f["group_name"])] = key
    base: dict[str, Any] = {"kind": kind.value}
    first = next(iter(keys.values()))
    if "status" in first:
        base["status"] = first["status"]
    text_keys = sorted({w[0] for w in wanted})
    best: dict[tuple, tuple] = {}  # repost key -> (created_at, _id)
    for i in range(0, len(text_keys), 500):
        cursor = coll.find({**base, "text_key": {"$in": text_keys[i:i + 500]}},
                           {"text_key": 1, "mode": 1, "sender_phone": 1, "group_name": 1, "created_at": 1})
        async for d in cursor:
            key = wanted.get((d.get("text_key"), d.get("mode"), d.get("sender_phone"), d.get("group_name")))
            if key is None:
                continue
            at = d.get("created_at") or datetime.min
            if key not in best or at > best[key][0]:
                best[key] = (at, d["_id"])
    return {key: v[1] for key, v in best.items()}


async def _create_items(kind, rows: list[dict], mode: str, ctx: dict, media: dict, img_cache: dict,
                        reason: Optional[str] = None, row_extras: Optional[list[dict]] = None,
                        **extra) -> int:
    """Store review items. Returns how many rows went in (new items + reposts).

    A row whose text is already waiting from the same sender in the same group
    only refreshes that item (``occurrences``, ``last_seen_at``, upload/run);
    without this, hourly reposts added ~10 copies of every row per day and filled
    the database. AI decisions are always stored: each one is its own order.

    ``row_extras``: extra fields per row (same order as ``rows``). The reposts of all rows are
    looked up with one query and refreshed with one bulk write, the new items inserted together."""
    from app.models.pipeline import PipelineItem, ReviewKind, ReviewStatus

    now = datetime.utcnow()
    coll = PipelineItem.get_motor_collection()
    prepared: list[tuple] = []  # (row, meta, data, dedupe key or None)
    repost_filters: dict[tuple, dict] = {}
    for row in rows:
        meta = row_meta(row)
        data = _item_base(row, mode, ctx)
        key = None
        if kind != ReviewKind.AI_DECISION and data.get("text_key"):
            f = _repost_filter(kind, data)
            key = tuple(sorted((k, str(v)) for k, v in f.items()))
            repost_filters.setdefault(key, f)
        prepared.append((row, meta, data, key))
    targets = await _existing_repost_targets(kind, repost_filters) if repost_filters else {}

    docs: list = []
    pending: dict[tuple, Any] = {}  # repost key → new doc in this batch
    refresh_hits: dict[tuple, list] = {}  # repost key → [rows that hit it, data of the last one]
    count = 0
    for n, (row, meta, data, key) in enumerate(prepared):
        count += 1
        if key is not None:
            if key in pending:
                pending[key].occurrences += 1
                continue
            if key in targets:  # waiting already: this row only refreshes that item
                hit = refresh_hits.setdefault(key, [0, None])
                hit[0] += 1
                hit[1] = data
                continue
        data["image_id"] = await _save_image(media, meta.get("image_file"), img_cache) if kind != ReviewKind.DISCARDED else None
        data["reason"] = row.get("_reason") or reason or meta.get("discard_reason") or row.get("Review Reason")
        if kind == ReviewKind.DISCARDED:
            data["expires_at"] = now + timedelta(days=DISCARD_TTL_DAYS)
            data["status"] = ReviewStatus.RESOLVED
        if kind == ReviewKind.NOT_IN_DATABASE:
            cands = meta.get("candidates") or []
            data["guessed_reference"] = (
                row.get("Referenz") or row.get("Reference") or row.get("WS-Code")
                or (cands[0].get("reference") if cands else None)
            )
            data["guessed_brand"] = row.get("Marke") or (cands[0].get("brand") if cands else None)
            data["expires_at"] = not_in_database_expiry(now)
        data.update(extra)
        if row_extras:
            data.update(row_extras[n])
        doc = PipelineItem(kind=kind, last_seen_at=now, **data)
        docs.append(doc)
        if key is not None:
            pending[key] = doc
    if refresh_hits:
        ops = []
        for key, (hits, data) in refresh_hits.items():
            refresh: dict[str, Any] = {
                "last_seen_at": now, "upload_id": data.get("upload_id"),
                "run_id": data.get("run_id"), "message_at": data.get("message_at"),
            }
            if kind == ReviewKind.DISCARDED:
                refresh["expires_at"] = now + timedelta(days=DISCARD_TTL_DAYS)
            elif kind == ReviewKind.NOT_IN_DATABASE:
                refresh["expires_at"] = not_in_database_expiry(now)
            ops.append(UpdateOne({"_id": targets[key]}, {"$inc": {"occurrences": hits}, "$set": refresh}))
        await coll.bulk_write(ops, ordered=False)
    if docs:
        await PipelineItem.insert_many(docs)
    return count


async def _find_order_for_row(ws_code: str, phone: str, text: str) -> Optional[str]:
    return (await _find_orders_for_rows([(ws_code, phone, text)])).get((ws_code, phone, text))


async def _find_orders_for_rows(triples: list[tuple]) -> dict[tuple, Optional[str]]:
    """(ws_code, phone, source text) -> id of the order that row became, for many rows with one read.

    The newest order with that text; else the dealer's most recently updated active order for the watch."""
    from app.models.order import Order

    wanted = set(triples)
    if not wanted:
        return {}
    out: dict[tuple, Optional[str]] = {t: None for t in wanted}
    codes = sorted({t[0] for t in wanted if t[0]})
    phones = sorted({t[1] for t in wanted})
    by_slot: dict[tuple, list[dict]] = {}
    for i in range(0, len(codes), 200):
        docs = await covered_reads.read(
            Order.get_motor_collection(),
            {"ws_code": {"$in": codes[i:i + 200]}, "whatsapp_phone": {"$in": phones}},
            {"ws_code": 1, "whatsapp_phone": 1, "source_text": 1, "status": 1, "created_at": 1, "updated_at": 1},
            covered_reads.BY_DEALER)
        for d in docs:
            by_slot.setdefault((d.get("ws_code"), d.get("whatsapp_phone")), []).append(d)
    for ws_code, phone, text in wanted:
        docs = by_slot.get((ws_code, phone), [])
        same_text = [d for d in docs if d.get("source_text") == text]
        pick = max(same_text, key=lambda d: d.get("created_at") or datetime.min) if same_text else None
        if pick is None:
            active = [d for d in docs if d.get("status") == "active"]
            pick = max(active, key=lambda d: d.get("updated_at") or datetime.min) if active else None
        out[(ws_code, phone, text)] = str(pick["_id"]) if pick else None
    return out


async def import_rows(rows: list[dict], admin, label: str, group_name: Optional[str],
                      *, guard: bool = False, timing: Optional[dict] = None,
                      defer_stats: bool = False) -> dict:
    """Import generator rows through the shared order import (repost-aware).

    ``guard``: check each row against the dealer's text before publishing (the
    automatic pipeline). Rows an admin confirmed on the approval page skip it."""
    from app.api.v1.endpoints.whatsapp import import_order_rows
    from app.models.whatsapp_import import ImportStatus, WhatsAppImport

    if not rows:
        return {"new_order_ids": [], "refreshed_order_ids": [], "unmatched_row_list": [],
                "quarantined_row_list": [], "no_phone_row_list": [],
                "guard_held_row_list": [], "guard_rejected_row_list": []}
    fieldnames = [k for k in rows[0].keys() if not str(k).startswith("_")]
    record = WhatsAppImport(
        filename=label,
        group_name=group_name or "Pipeline",
        imported_by=str(admin.id),
        imported_by_name="Generator pipeline (automatic)",
        status=ImportStatus.PROCESSING,
    )
    await record.insert()
    try:
        return await import_order_rows(
            rows, fieldnames, record, admin, require_phone=True, dispatch_alerts=False, guard=guard,
            timing=timing, defer_stats=defer_stats,
        )
    except Exception as exc:
        record.status = ImportStatus.FAILED
        record.error_message = str(exc)[:300]
        record.completed_at = datetime.utcnow()
        await record.save()
        raise


# --------------------------------------------------------------------------- #
# Same-line checks after matching (Kenan, 1 Dec 2026)
# --------------------------------------------------------------------------- #

_NUM_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d{3})+(?!\d)|\d+(?:[.,]\d+)?)\s*(k|m|mil|mio)?(?![a-z])", re.I)
_DIGITS_RE = re.compile(r"\d{3,}")


def _numbers(text: str) -> list[float]:
    """Price-like numbers in a line: "465,000", "$465000", "575k", "1.25M"."""
    out = []
    for raw, unit in _NUM_RE.findall(text or ""):
        compact = raw
        if re.fullmatch(r"\d{1,3}([.,]\d{3})+", compact):
            value = float(re.sub(r"[.,]", "", compact))
        else:
            try:
                value = float(compact.replace(",", "."))
            except ValueError:
                continue
        unit = (unit or "").lower()
        value *= 1_000 if unit == "k" else 1_000_000 if unit in ("m", "mil", "mio") else 1
        out.append(value)
    return out


def _price_value(row: dict) -> Optional[float]:
    nums = [n for n in _numbers(str(row.get("Preis") or row.get("Price") or "")) if n >= 100]
    return nums[0] if nums else None


def _ref_digits(reference: Optional[str]) -> Optional[str]:
    m = _DIGITS_RE.search(reference or "")
    return m.group(0) if m else None


def _has_digits(line: str, digits: str) -> bool:
    return re.search(rf"(?<!\d){digits}(?!\d)", line) is not None


def price_on_other_line(text: Optional[str], reference: Optional[str], price: Optional[float]) -> bool:
    """True when the row's price stands on another watch's line and the watch's own line has a
    different price ("126505Sundust n11 $465000 / 126515mete n11 $575000" became a 465,000
    Meteorit). Block lists (reference on one line, price below) never trigger it."""
    digits = _ref_digits(reference)
    if not text or not digits or not price:
        return False
    lines = [ln for ln in str(text).splitlines() if ln.strip()]

    def other_prices(line: str) -> list[float]:
        # The reference itself ("126515mete", "15416CD.OO.1225CD.01") is not a price, nor a year.
        line = re.sub(r"[A-Za-z]*\d*[A-Za-z]*(?<!\d)" + digits + r"[\w./-]*", " ", line)
        return [n for n in _numbers(line) if n >= 1000 and not 1900 <= n <= 2100]

    def same(a: float, b: float) -> bool:
        return abs(a - b) <= 0.005 * max(a, b)

    own = [ln for ln in lines if _has_digits(ln, digits)]
    if not own or any(any(same(n, price) for n in _numbers(ln)) for ln in own):
        return False  # the price is on the watch's own line (or the watch is not on a line)
    priced_elsewhere = any(any(same(n, price) for n in _numbers(ln)) for ln in lines if ln not in own)
    own_has_other_price = any(other_prices(ln) for ln in own)
    return priced_elsewhere and own_has_other_price


_SUFFIX_RE = "(?<!\\d){digits}([a-z]{{1,3}})(?![a-z])"


def _spelling(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def reference_letters_differ(text: Optional[str], reference: Optional[str],
                             spellings: tuple = ()) -> Optional[str]:
    """The reference as the dealer wrote it when its letter code differs from the matched watch
    ("15416ce" matched to 15416CD), else None.

    Dealers attach colour codes ("278288g", "116518yml", "126515cho"), so only a code of the same
    length (2-3 letters) right after the digits counts, and never one the watch is known by
    (WS code, reference, aliases in ``spellings``). On 32,864 live orders it flags none."""
    m = re.match(r"\D*(\d{3,})([A-Za-z]{2,3})(?![A-Za-z])", reference or "")
    if not text or not m:
        return None
    digits, letters = m.group(1), m.group(2).lower()
    written = [w for w in re.findall(_SUFFIX_RE.format(digits=digits), str(text).lower())]
    if not written or any(w.startswith(letters) or letters.startswith(w) for w in written):
        return None
    candidates = [w for w in written if len(w) == len(letters)]
    known = [_spelling(x) for x in spellings if x]
    for w in candidates:
        if not any(k.startswith(digits + w) for k in known):
            return f"{digits}{w.upper()}"
    return None


def _row_reference(row: dict, ws_code: Optional[str] = None) -> Optional[str]:
    """The catalog reference of the watch the row was matched to."""
    code = ws_code or row.get("WS-Code")
    for c in row_meta(row).get("candidates") or []:
        if c.get("ws_code") == code and c.get("reference"):
            return c["reference"]
    return code


def same_line_check(row: dict, ws_code: Optional[str] = None,
                    spellings: Optional[dict] = None) -> tuple[Optional[str], Optional[str]]:
    """("unsure", reason) / ("new", written reference) / (None, None) for a matched row.
    ``spellings``: ws_code → the watch's known spellings (WS code, reference, aliases)."""
    text = row_source_text(row)
    code = ws_code or row.get("WS-Code")
    reference = _row_reference(row, ws_code)
    written = reference_letters_differ(text, reference, tuple((spellings or {}).get(code, (code, reference))))
    if written:
        return "new", written
    if price_on_other_line(text, reference, _price_value(row)):
        return "unsure", "Price stands on another watch's line"
    return None, None


async def _watch_spellings(codes: set) -> dict:
    from app.models.watch import Watch

    out: dict = {}
    codes = [c for c in codes if c]
    if not codes:
        return out
    async for w in Watch.get_motor_collection().find({"ws_code": {"$in": codes}},
                                                     {"ws_code": 1, "reference": 1, "aliases": 1}):
        out[w["ws_code"]] = (w["ws_code"], w.get("reference"), *(w.get("aliases") or []))
    return out


async def route_rows(buckets: dict[str, list[dict]], mode: str, ctx: dict, media: dict, admin) -> dict:
    """Route one generator run's rows (spec §1.4–1.8). Returns stats + new order ids."""
    from app.models.pipeline import ReviewKind
    from app.services import ai_review

    img_cache: dict = {}
    stats: dict[str, Any] = {"mode": mode}
    group_name = ctx.get("group_name")
    run_id = ctx.get("run_id")
    timing: Optional[dict] = ctx.get("timing")  # filled by the caller's per-export timing log
    lap_at = time.monotonic()

    def lap(name: str) -> None:
        """Time since the previous lap, added to timing["route_<mode>_<name>"]."""
        nonlocal lap_at
        now_ = time.monotonic()
        if timing is not None:
            k = f"route_{mode}_{name}"
            timing[k] = timing.get(k, 0.0) + now_ - lap_at
        lap_at = now_

    def tag(row: dict, method: str, **more) -> dict:
        r = dict(row)
        r["_import"] = {
            "match_method": method,
            "source_text": row_source_text(row) or None,
            "source_group": group_name,
            "source_run_id": run_id,
            "match_rule_id": row_meta(row).get("rule_id"),
            "date_from_photo": bool(row.get("_date_from_photo") or row_meta(row).get("date_from_photo")),
            **more,
        }
        return r

    unsure_rows: list[dict] = []
    new_watch_rows: list[dict] = []  # dealer wrote a reference the catalog lacks → New watches

    matched_rows = list(buckets.get("matched", [])) + list(buckets.get("matched_via_image", []))
    spellings = await _watch_spellings(
        {r.get("WS-Code") for r in matched_rows}
        | {c.get("ws_code") for r in buckets.get("needs_review", []) for c in row_meta(r).get("candidates") or []})

    def passes_same_line(row: dict, ws_code: Optional[str] = None) -> bool:
        verdict, detail = same_line_check(row, ws_code, spellings)
        if verdict == "new":
            new_watch_rows.append(dict(row, Referenz=detail,
                                       _reason=f"{detail} written, matched {ws_code or row.get('WS-Code')}"))
        elif verdict == "unsure":
            unsure_rows.append(dict(row, _reason=detail))
        return verdict is None

    def by_rule(row: dict) -> bool:
        # A matching rule's assignment is the admin's decision; the spelling check does not
        # second-guess it.
        meta = row_meta(row)
        return bool(meta.get("rule_id")) and not meta.get("rule_review")

    auto = [tag(r, "rule") for r in buckets.get("matched", []) if by_rule(r)]
    auto += [tag(r, "exact") for r in buckets.get("matched", []) if not by_rule(r) and passes_same_line(r)]
    auto += [tag(r, "image") for r in buckets.get("matched_via_image", []) if passes_same_line(r)]

    # needs_review → AI
    review_input = []
    review_rows_by_id: dict[str, dict] = {}
    for i, row in enumerate(buckets.get("needs_review", [])):
        meta = row_meta(row)
        if meta.get("currency_unknown"):
            r = dict(row)
            r["_reason"] = "Unknown currency"
            unsure_rows.append(r)
            continue
        if meta.get("rule_review"):
            # A matching rule sent it to review: the AI must not match it again.
            r = dict(row)
            r["_reason"] = meta.get("review_reason") or f"Matching rule {meta.get('rule_id')}"
            unsure_rows.append(r)
            continue
        rid = str(i)
        review_rows_by_id[rid] = row
        review_input.append({"id": rid, "text": row_source_text(row), "candidates": meta.get("candidates") or [],
                             "mode": mode, "sender": row_phone(row)})  # mode / sender scope the verdict cache
    lap("prep")
    decisions = await ai_review.review_rows(review_input) if review_input else {}
    _raise_if_ai_exhausted()
    lap("ai")

    ai_rows: list[tuple[dict, Any]] = []
    for rid, row in review_rows_by_id.items():
        d = decisions.get(rid)
        if d and d.sure and d.ws_code:
            if not passes_same_line(row, d.ws_code):
                continue
            r = dict(row)
            r["WS-Code"] = d.ws_code
            image_id = await _save_image(media, row_meta(row).get("image_file"), img_cache)
            ai_rows.append((tag(r, "ai", ai_reason=d.reason, source_image=image_url(image_id)), d))
        else:
            r = dict(row)
            r["_reason"] = (d.reason if d else None) or row.get("Review Reason") or "AI was not sure"
            unsure_rows.append(r)

    lap("ai_rows")
    import_timing: dict[str, float] = {}
    auto_result = await import_rows(auto, admin, f"pipeline-{mode.lower()}-{run_id}.csv", group_name, guard=True,
                                    timing=import_timing, defer_stats=True)
    ai_result = await import_rows([r for r, _ in ai_rows], admin, f"pipeline-ai-{mode.lower()}-{run_id}.csv",
                                  group_name, guard=True, timing=import_timing, defer_stats=True)
    lap("import")
    if timing is not None:  # where inside the import the time went (load / rows / write / recompute)
        for k, v in import_timing.items():
            timing[f"route_{mode}_import_{k}"] = timing.get(f"route_{mode}_import_{k}", 0.0) + v

    # AI decisions tab: one entry per AI-imported row (with the order it became).
    ai_unimported_texts = {
        (row_source_text(r), row_phone(r))
        for r in ai_result.get("unmatched_row_list", []) + ai_result.get("quarantined_row_list", [])
        + ai_result.get("no_phone_row_list", []) + ai_result.get("guard_held_row_list", [])
        + ai_result.get("guard_rejected_row_list", [])
    }
    ai_done = [(r, d) for r, d in ai_rows if (row_source_text(r), row_phone(r)) not in ai_unimported_texts]
    order_ids = await _find_orders_for_rows([(d.ws_code, row_phone(r), row_source_text(r)) for r, d in ai_done])
    ai_items = await _create_items(
        ReviewKind.AI_DECISION, [r for r, _ in ai_done], mode, ctx, media, img_cache,
        row_extras=[{"ai_ws_code": d.ws_code, "ai_reason": d.reason,
                     "order_id": order_ids.get((d.ws_code, row_phone(r), row_source_text(r)))} for r, d in ai_done],
    )
    await suggest_aliases([(d.alias, d.ws_code, row_source_text(r)) for r, d in ai_done])

    # Rows the import could not publish go to a human.
    for result in (auto_result, ai_result):
        for r in result.get("unmatched_row_list", []):
            r = dict(r)
            r["_reason"] = r.get("_reason") or f"WS code {r.get('WS-Code') or '?'} not in the active catalog"
            unsure_rows.append(r)
        for r in result.get("quarantined_row_list", []):
            r = dict(r)
            r["_reason"] = r.get("Preis-Flag") or "Price check"
            unsure_rows.append(r)
        # The guard found no evidence in the dealer's text: a human decides.
        for r in result.get("guard_held_row_list", []):
            r = dict(r)
            r["_reason"] = f"Guard: {r.get('Guard') or 'no evidence in the text'}"
            unsure_rows.append(r)
    guard_rejected = [
        dict(r, _reason=f"Guard: {r.get('Guard') or 'rejected'}")
        for result in (auto_result, ai_result) for r in result.get("guard_rejected_row_list", [])
    ]

    no_phone = auto_result.get("no_phone_row_list", []) + ai_result.get("no_phone_row_list", [])
    discarded = list(buckets.get("discarded", []))
    aftermarket = [dict(r, _reason="Aftermarket — never imported") for r in buckets.get("aftermarket", [])]

    stats["imported"] = len(auto_result.get("new_order_ids", []))
    stats["ai_imported"] = len(ai_result.get("new_order_ids", []))
    stats["refreshed"] = len(auto_result.get("refreshed_order_ids", [])) + len(ai_result.get("refreshed_order_ids", []))
    stats["ai_decisions"] = ai_items
    stats["unsure"] = await _create_items(ReviewKind.UNSURE, unsure_rows, mode, ctx, media, img_cache)
    stats["not_in_database"] = await _create_items(
        ReviewKind.NOT_IN_DATABASE, list(buckets.get("not_in_database", [])) + new_watch_rows,
        mode, ctx, media, img_cache)
    stats["same_line_held"] = len(new_watch_rows) + sum(
        1 for r in unsure_rows if r.get("_reason") == "Price stands on another watch's line")
    stats["discarded"] = await _create_items(ReviewKind.DISCARDED, discarded, mode, ctx, media, img_cache)
    stats["discarded"] += await _create_items(ReviewKind.DISCARDED, aftermarket, mode, ctx, media, img_cache)
    stats["discarded"] += await _create_items(ReviewKind.DISCARDED, guard_rejected, mode, ctx, media, img_cache)
    stats["guard_held"] = sum(len(r.get("guard_held_row_list", [])) for r in (auto_result, ai_result))
    stats["guard_rejected"] = len(guard_rejected)
    stats["discarded"] += await _create_items(
        ReviewKind.DISCARDED, no_phone, mode, ctx, media, img_cache, reason="No phone number")
    stats["new_order_ids"] = auto_result.get("new_order_ids", []) + ai_result.get("new_order_ids", [])
    lap("items")
    return stats


async def _run_generator(chat_txt: str, media: dict, group_name: str, mode: str,
                         ref: datetime, admin_id: str) -> tuple[str, dict]:
    """Run the generator and return (run_id, rows by bucket).

    Uses the structured-output contract (``run_generator_on_export`` +
    ``load_run_rows``). When an older generator without it is deployed, falls back
    to ``process_generation`` and parses its CSVs (rows then carry no ``_meta``:
    no candidates, no photos — the AI review leaves such rows unsure).
    """
    from app.services import wtb_wts_service as gen

    if hasattr(gen, "run_generator_on_export") and hasattr(gen, "load_run_rows"):
        run_id = await gen.run_generator_on_export(
            chat_txt, media or None, group_name, mode, ref.month, ref.year, admin_id,
        )
        rows = await gen.load_run_rows(run_id)
        # Read once, here; the rows live on in PipelineItems and orders.
        await gen.discard_run_rows(run_id)
        return str(run_id), rows or {}

    import csv as _csv

    result = await gen.process_generation(
        txt_content=chat_txt, mode=mode, ref_month=ref.month, ref_year=ref.year,
        group_name=group_name, media_archive=media or None,
    )

    def parse(key: str) -> list[dict]:
        text = (result.get(key) or "").lstrip("\ufeff")
        return list(_csv.DictReader(io.StringIO(text))) if text.strip() else []

    return f"legacy-{datetime.utcnow():%Y%m%d%H%M%S}-{mode}", {
        "matched": parse("matched_csv"),
        "matched_via_image": parse("matched_via_image_csv"),
        "needs_review": parse("needs_review_csv"),
        "not_in_database": parse("not_in_database_csv"),
        "discarded": [],
        "aftermarket": [],
    }


def _slot() -> asyncio.Semaphore:
    from app.core.config import settings

    loop = asyncio.get_running_loop()
    if loop not in _slots:
        _slots.clear()
        _group_locks.clear()
        _inflight.clear()
        _slots[loop] = asyncio.Semaphore(max(1, settings.PIPELINE_WORKERS))
    return _slots[loop]


def _group_lock(group_name: str) -> asyncio.Lock:
    _slot()  # resets the locks when the event loop changed
    key = (asyncio.get_running_loop(), group_name)
    if key not in _group_locks:
        _group_locks[key] = asyncio.Lock()
    return _group_locks[key]


async def process_upload(upload_id: str, leased: bool = False) -> dict:
    """Process one stored upload. Safe to call more than once (status-guarded).

    Waits for a free slot and for the group's other upload *before* claiming, so
    queued uploads stay ``received`` (not ``processing``) until their turn.
    With several pipeline processes the group's other upload is excluded by a lease in MongoDB
    (``leased``: the caller already holds it, as the drain does)."""
    from app.models.pipeline import PipelineUpload

    doc = await PipelineUpload.get_motor_collection().find_one({"_id": ObjectId(upload_id)}, {"group_name": 1})
    if not doc:
        return {"skipped": True}
    if pipeline_multi.enabled() and not leased:
        async with pipeline_multi.group_lease(doc["group_name"]), _group_lock(doc["group_name"]), _slot():
            return await _process_one(upload_id)
    async with _group_lock(doc["group_name"]), _slot():
        return await _process_one(upload_id)


async def _process_one(upload_id: str) -> dict:
    from app.models.pipeline import PipelineUpload, UploadStatus

    claimed = await PipelineUpload.get_motor_collection().find_one_and_update(
        {"_id": ObjectId(upload_id), "status": {"$in": [UploadStatus.RECEIVED.value, UploadStatus.FAILED.value]},
         "attempts": {"$lt": MAX_ATTEMPTS}},
        {"$set": {"status": UploadStatus.PROCESSING.value, "heartbeat_at": datetime.utcnow()},
         "$inc": {"attempts": 1}},
    )
    if not claimed:
        return {"skipped": True}
    _claimed_here.add(upload_id)
    heartbeat = asyncio.create_task(_heartbeat(upload_id, claimed.get("group_name")))
    t0 = time.monotonic()
    upload = await PipelineUpload.get(ObjectId(upload_id))
    try:
        reason = await pause_reason()
        if reason:
            raise ProcessingPaused(reason)
        try:
            stats = await asyncio.wait_for(_process_claimed(upload), UPLOAD_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            raise RuntimeError(f"no result after {UPLOAD_TIMEOUT_SECONDS // 60} min; stopped")
        timing = stats.get("timing") or {}
        logger.info("pipeline: %s done in %.0fs: %s new message(s), %s parsed, %s repost(s), %s waited, "
                    "%s new order(s); %s", upload.group_name, time.monotonic() - t0, stats.get("new_messages", 0),
                    stats.get("parsed", 0), stats.get("reposts_skipped", 0), stats.get("reposts_waited", 0),
                    stats.get("new_orders", 0), ", ".join(f"{k} {v:.0f}s" if v >= 10 else f"{k} {v:.1f}s" for k, v in timing.items()))
        upload.status = UploadStatus.DONE
        upload.stats = {k: v for k, v in stats.items() if k != "new_order_ids"}
        upload.error = None
        upload.processed_at = datetime.utcnow()
        await upload.save()
        # Processed → the raw export is no longer needed.
        await _delete(UPLOAD_BUCKET, upload.chat_gridfs_id)
        await _delete(UPLOAD_BUCKET, upload.media_gridfs_id)
        return stats
    except ProcessingPaused as exc:
        upload.status = UploadStatus.RECEIVED
        upload.attempts = max(0, upload.attempts - 1)
        upload.error = f"Waiting: {exc}"[:500]
        await upload.save()
        return {"paused": str(exc)}
    except Exception as exc:
        logger.exception("pipeline: upload %s (%s) failed: %s", upload_id, upload.group_name, exc)
        upload.error = str(exc)[:460]
        if upload.attempts < MAX_ATTEMPTS:
            _queue_again(upload)
            upload.error += f" (attempt {upload.attempts} of {MAX_ATTEMPTS}, queued again)"
        else:
            upload.status = UploadStatus.FAILED
            upload.error += f" (attempt {upload.attempts} of {MAX_ATTEMPTS}, not retried)"
        await upload.save()
        return {"error": upload.error}
    finally:
        heartbeat.cancel()
        _claimed_here.discard(upload_id)


def _queue_again(upload) -> None:
    """Put a failed upload back in the queue as a backfill: an export holds about an hour of messages, and
    the group's later exports move the watermark past them before the retry runs. It waits behind the live
    exports, so one that keeps failing holds nothing up, and starts where this attempt did
    (``processed_from``). 22 Dec 2026: 16 exports timed out, stayed ``failed`` and were never read again."""
    from app.models.pipeline import UploadStatus

    upload.status = UploadStatus.RECEIVED
    upload.backfill = True


async def _heartbeat(upload_id: str, group_name: Optional[str] = None) -> None:
    """Mark the upload as alive while this instance processes it (and, with several pipeline
    processes, keep its group lease and message claims from expiring)."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            await PipelineUpload.get_motor_collection().update_one(
                {"_id": ObjectId(upload_id), "status": UploadStatus.PROCESSING.value},
                {"$set": {"heartbeat_at": datetime.utcnow()}},
            )
            if pipeline_multi.enabled() and group_name:
                await pipeline_multi.renew(group_name, upload_id)
        except Exception as exc:  # a missed beat only risks a duplicate run, never a lost one
            logger.warning("pipeline: heartbeat for %s failed: %s", upload_id, str(exc)[:200])


def runs_pipeline() -> bool:
    """False in the API-only process: there uploads are only queued, the worker service drains them."""
    from app.core.config import settings

    return (settings.PROCESS_ROLE or "all").strip().lower() != "api"


QUEUE_POLL_SECONDS = 5


def kick_processing() -> None:
    """Start the background worker unless it is already running. It works through
    every ``received`` upload: live exports oldest first, then backfills, up to
    ``PIPELINE_WORKERS`` groups at a time. A no-op in the API-only process."""
    global _drain_task
    if not runs_pipeline():
        return
    if pipeline_multi.enabled() and not pipeline_multi.is_child():
        pipeline_multi.wake()  # the supervisor starts the child processes
        return
    if _drain_task is None or _drain_task.done():
        _drain_task = asyncio.create_task(_drain_received())


async def processing_groups(group: Optional[str] = None) -> set[str]:
    """Groups with an upload still marked "processing". Their next upload must wait, also when nobody
    holds the group any more (a stopped instance, before the recovery sweep requeued its upload): a
    later export processed first moves the watermark past it and the retry reads nothing."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    query: dict[str, Any] = {"status": UploadStatus.PROCESSING.value}
    if group is not None:
        query["group_name"] = group
    docs = await PipelineUpload.get_motor_collection().find(query, {"group_name": 1}).to_list(None)
    return {d["group_name"] for d in docs}


async def best_waiting(query: dict):
    """The waiting upload to take next among ``query``: live uploads oldest first (a group's watermark
    moves forward in order), then backfills newest first. With PIPELINE_LIVE_FIRST_MINUTES set, a live
    upload received within that window goes before the older queue (see ``set_aside_older``)."""
    from app.core.config import settings
    from app.models.pipeline import PipelineUpload

    async def first(extra: dict, order: int):
        found = await PipelineUpload.find({**query, **extra}).sort([("received_at", order)]).limit(1).to_list()
        return found[0] if found else None

    live = {"backfill": {"$ne": True}}
    nxt = None
    if settings.PIPELINE_LIVE_FIRST_MINUTES > 0:
        since = datetime.utcnow() - timedelta(minutes=settings.PIPELINE_LIVE_FIRST_MINUTES)
        nxt = await first({**live, "received_at": {"$gte": since}}, 1)
    return nxt or await first(live, 1) or await first({"backfill": True}, -1)


async def set_aside_older(upload) -> int:
    """``upload`` is about to run before older live uploads of its group (the live-first lane): turn
    those into backfills that start at today's watermark, so they still read their messages after
    this one moved it. Call while holding the group (lease, or the picking lock)."""
    from app.core.config import settings
    from app.models.pipeline import PipelineGroupState, PipelineUpload, UploadStatus

    if settings.PIPELINE_LIVE_FIRST_MINUTES <= 0 or upload.backfill:
        return 0
    coll = PipelineUpload.get_motor_collection()
    older = {"group_name": upload.group_name, "status": UploadStatus.RECEIVED.value, "backfill": {"$ne": True},
             "received_at": {"$lt": upload.received_at}}
    if await coll.find_one(older, {"_id": 1}) is None:
        return 0
    state = await PipelineGroupState.find_one({"group_name": upload.group_name})
    after = (state.last_message_at if state else None) or datetime.utcnow() - timedelta(days=FIRST_RUN_DAYS)
    res = await coll.update_many(older, {"$set": {"backfill": True, "processed_from": after}})
    return res.modified_count


async def _next_upload(seen: set[str]):
    """The next waiting upload whose group no other worker is processing."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    if pipeline_multi.enabled():
        return await pipeline_multi.next_upload(seen, _active_groups)  # leases the group
    query: dict[str, Any] = {"status": UploadStatus.RECEIVED.value, "attempts": {"$lt": MAX_ATTEMPTS},
                             "_id": {"$nin": [ObjectId(i) for i in seen]}}
    blocked = set(_active_groups) | await processing_groups()
    if blocked:
        query["group_name"] = {"$nin": list(blocked)}
    nxt = await best_waiting(query)
    if nxt is not None:
        await set_aside_older(nxt)
    return nxt


async def _drain_received() -> None:
    seen: set[str] = set()
    paused = await _drain_workers(seen)
    if paused:
        logger.warning("pipeline: processing paused (%s); trying again in %d min",
                       paused, PAUSE_RETRY_SECONDS // 60)
        _schedule_retry()
    elif await _waiting_count(seen):
        # Uploads that arrived while the last workers finished: go again.
        kick_later()
    else:
        _schedule_idle_release()


async def _drain_workers(seen: set[str]) -> Optional[str]:
    """Run the workers until nothing is waiting and nobody is busy. Returns the reason processing
    paused, or None. (A pipeline child calls this directly; see pipeline_multi.child_main.)"""
    from app.core.config import settings

    cross = pipeline_multi.enabled()
    # ``seen``: each upload is tried once per drain; never spin on one
    state = {"paused": None}
    # One worker picks at a time and marks its upload taken before the next one asks. Without this
    # all workers got the same upload and waited on its group lock for the whole run: 8 workers
    # processed 1-3 uploads at a time (Dec 2026).
    picking = asyncio.Lock()

    # A worker that finds nothing to pick waits instead of leaving while another one is still busy.
    # It used to return: when the queue ran empty, all but the worker on the longest upload left,
    # the next hourly batch arrived before that one finished, and it then worked through every
    # later batch alone (8 Dec 2026: 1 of 8 workers, ~20 uploads/h against ~80 arriving, 9 h behind).
    # The drain ends only when nothing is waiting and nobody is busy.
    pool = {"busy": 0, "done": False}

    async def worker() -> None:
        while state["paused"] is None and not pool["done"]:
            async with picking:
                if pool["done"]:
                    return
                upload = await _next_upload(seen)
                if upload is None:
                    # A waiting upload may be blocked by another process's group lease or by an
                    # abandoned "processing" one: keep polling (cheaply) instead of ending the drain.
                    if pool["busy"] == 0 and not await _waiting_count(seen):
                        pool["done"] = True
                        return
                else:
                    upload_id = str(upload.id)
                    seen.add(upload_id)
                    _active_groups.add(upload.group_name)
                    pool["busy"] += 1
            if upload is None:
                await asyncio.sleep(QUEUE_POLL_SECONDS)
                continue
            try:
                result = await (process_upload(upload_id, leased=True) if cross else process_upload(upload_id))
            except Exception as exc:  # process_upload records failures itself; this is the DB going away
                # The worker stays: one that left never came back for the rest of the drain.
                logger.exception("pipeline: worker could not process %s: %s", upload_id, exc)
                result = None
                await asyncio.sleep(QUEUE_POLL_SECONDS)
            finally:
                pool["busy"] -= 1
                _active_groups.discard(upload.group_name)
                if cross:  # after the status was written: the group's next upload may start now
                    await pipeline_multi.release_lease(upload.group_name)
            if isinstance(result, dict) and result.get("paused"):
                state["paused"] = result["paused"]

    await asyncio.gather(*(worker() for _ in range(max(1, settings.PIPELINE_WORKERS))))
    return state["paused"]


IDLE_RELEASE_SECONDS = 300
_idle_task: Optional[asyncio.Task] = None


def release_idle_memory() -> None:
    """Stop the matching processes and hand freed memory back to the system. They hold the catalog
    index and whatever the last large exports left behind; the next upload starts them again
    (about a second per process)."""
    import ctypes
    import gc

    from app.services import wtb_wts_service as gen

    gen._reset_parse_pool()
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)  # glibc keeps freed memory otherwise; no-op elsewhere
    except Exception:
        pass
    logger.info("pipeline: idle for %d min, matching processes stopped and memory released",
                IDLE_RELEASE_SECONDS // 60)


def _schedule_idle_release() -> None:
    """After a drain that left nothing waiting: release memory if no new drain starts meanwhile."""
    global _idle_task

    async def later() -> None:
        await asyncio.sleep(IDLE_RELEASE_SECONDS)
        if _drain_task is None or _drain_task.done():
            release_idle_memory()

    if _idle_task is not None and not _idle_task.done():
        _idle_task.cancel()
    _idle_task = asyncio.create_task(later())


async def _waiting_count(seen: set[str]) -> int:
    from app.models.pipeline import PipelineUpload, UploadStatus

    return await PipelineUpload.get_motor_collection().count_documents({
        "status": UploadStatus.RECEIVED.value, "attempts": {"$lt": MAX_ATTEMPTS},
        "_id": {"$nin": [ObjectId(i) for i in seen]},
    })


def kick_later() -> None:
    asyncio.get_running_loop().call_soon(kick_processing)


def _schedule_retry(delay: float = None) -> None:
    global _retry_task
    if _retry_task is not None and not _retry_task.done():
        return

    async def _later():
        await asyncio.sleep(PAUSE_RETRY_SECONDS if delay is None else delay)
        kick_processing()

    _retry_task = asyncio.create_task(_later())


async def database_size_mib() -> float:
    """Data plus indexes in MiB — what the Atlas space quota counts."""
    from app.models.pipeline import PipelineUpload

    stats = await PipelineUpload.get_motor_collection().database.command("dbstats")
    return (stats.get("dataSize", 0) + stats.get("indexSize", 0)) / (1024 * 1024)


async def database_disk_percent() -> Optional[float]:
    """How full the cluster's disk is, in percent; None when the server does not report it."""
    from app.models.pipeline import PipelineUpload

    stats = await PipelineUpload.get_motor_collection().database.command("dbstats")
    total = stats.get("fsTotalSize") or 0
    return 100.0 * (stats.get("fsUsedSize") or 0) / total if total else None


async def pause_reason() -> Optional[str]:
    """Why uploads must not be processed right now, or None."""
    from app.core.config import settings

    blocked = ai_blocked_provider()
    if blocked:
        return f"AI provider {blocked} is out of credit"
    percent = settings.PIPELINE_PAUSE_DISK_PERCENT
    if percent:
        try:
            used = await database_disk_percent()
        except Exception as exc:  # stats unavailable: do not block processing on it
            logger.warning("pipeline: could not read database disk use: %s", exc)
            used = None
        if used is not None and used >= percent:
            logger.error("pipeline: database disk is %.0f %% full (pause limit %d %%); processing paused",
                         used, percent)
            return f"Database disk is {used:.0f} % full, at or above the {percent} % pause limit"
    limit = settings.PIPELINE_PAUSE_DATA_MB
    if limit:
        try:
            size = await database_size_mib()
        except Exception as exc:  # stats unavailable: do not block processing on it
            logger.warning("pipeline: could not read database size: %s", exc)
            return None
        if size > limit:
            logger.error("pipeline: database holds %.0f MiB (pause limit %d MiB); processing paused",
                         size, limit)
            return f"Database holds {size:.0f} MiB, above the {limit} MiB pause limit"
    return None


def ai_blocked_provider() -> Optional[str]:
    """The provider that blocks processing, or None. OpenAI-only steps (matching, verification)
    need OpenAI; the review runs on any configured provider, so one exhausted provider only
    blocks when no other can review."""
    from app.services import ai_credit, ai_review

    if ai_credit.is_exhausted("openai"):
        return "openai"
    return ai_review.blocked_provider()


def _raise_if_ai_exhausted() -> None:
    blocked = ai_blocked_provider()
    if blocked:
        raise ProcessingPaused(f"AI provider {blocked} is out of credit")


async def queue_pending(limit: int = 20) -> int:
    """Queue failed uploads (attempts left) for another try and start the worker.
    Returns how many uploads are waiting now."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    coll = PipelineUpload.get_motor_collection()
    failed = await coll.find(
        {"status": UploadStatus.FAILED.value, "attempts": {"$lt": MAX_ATTEMPTS}}, {"_id": 1}
    ).sort("received_at", 1).limit(limit).to_list(limit)
    if failed:
        await coll.update_many(
            {"_id": {"$in": [d["_id"] for d in failed]}, "status": UploadStatus.FAILED.value},
            # A backfill, as in ``_queue_again``: the group's watermark has moved past these messages.
            {"$set": {"status": UploadStatus.RECEIVED.value, "backfill": True}},
        )
    kick_processing()
    return await coll.count_documents({"status": UploadStatus.RECEIVED.value, "attempts": {"$lt": MAX_ATTEMPTS}})


async def _delete_unused_images(candidates: set[str], batch: int = 5000) -> int:
    """Delete the photos in ``candidates`` that no review item and no order
    (``source_image`` URL) uses any more."""
    from app.models.order import Order
    from app.models.pipeline import PipelineItem

    coll = PipelineItem.get_motor_collection()
    images = [c for c in candidates if c]
    in_use: set[str] = set()
    for i in range(0, len(images), batch):
        chunk = images[i:i + batch]
        # "$type": "string" lets both queries use their partial index (only rows with a photo)
        in_use.update(await coll.distinct("image_id", {"image_id": {"$in": chunk, "$type": "string"}}))
        urls = [image_url(x) for x in chunk]
        async for o in Order.get_motor_collection().find({"source_image": {"$in": urls, "$type": "string"}},
                                                         {"source_image": 1}):
            in_use.add(o["source_image"].rsplit("/", 1)[-1])
    deleted = 0
    for image_id in set(images) - in_use:
        try:
            await _delete(IMAGE_BUCKET, image_id)
            deleted += 1
        except Exception as exc:
            logger.warning("pipeline: could not delete image %s: %s", image_id, exc)
    return deleted


async def _delete_items(query: dict, batch: int = 5000) -> tuple[int, set[str]]:
    """Delete the review items matching ``query`` in batches.
    Returns (deleted, their image ids)."""
    from app.models.pipeline import PipelineItem

    coll = PipelineItem.get_motor_collection()
    deleted = 0
    images: set[str] = set()
    while True:
        docs = await coll.find(query, {"_id": 1, "image_id": 1}).limit(batch).to_list(batch)
        if not docs:
            return deleted, images
        images.update(d["image_id"] for d in docs if d.get("image_id"))
        deleted += (await coll.delete_many({"_id": {"$in": [d["_id"] for d in docs]}})).deleted_count


async def apply_review_retention(now: Optional[datetime] = None) -> dict:
    """Delete-only first (works while Atlas blocks writes):

    - Unsure rows from the AI credit outage (``OUTAGE_*``): never reviewed.
    - Waiting not-in-database rows nobody reposted for ``NOT_IN_DATABASE_TTL_DAYS``.
    - Photos only those rows used.

    ``set_missing_expiry`` then covers rows stored before the expiry existed."""
    from app.models.pipeline import ReviewKind, ReviewStatus

    now = now or datetime.utcnow()
    outage, img1 = await _delete_items({
        "kind": ReviewKind.UNSURE.value, "status": ReviewStatus.PENDING.value,
        "reason": OUTAGE_REASON, "created_at": {"$gte": OUTAGE_START, "$lt": OUTAGE_END},
    })
    cutoff = now - timedelta(days=NOT_IN_DATABASE_TTL_DAYS)
    stale, img2 = await _delete_items({
        "kind": ReviewKind.NOT_IN_DATABASE.value, "status": ReviewStatus.PENDING.value,
        "$or": [{"last_seen_at": {"$lt": cutoff}},
                {"last_seen_at": None, "created_at": {"$lt": cutoff}}],
    })
    images = await _delete_unused_images(img1 | img2)
    if outage or stale:
        logger.warning("pipeline: retention removed %d outage item(s), %d stale not-in-database "
                       "item(s), %d photo(s)", outage, stale, images)

    return {"outage_deleted": outage, "stale_deleted": stale, "images_deleted": images}


async def set_missing_expiry(now: Optional[datetime] = None) -> int:
    """Give waiting not-in-database rows stored before the expiry existed one
    (last seen + ``NOT_IN_DATABASE_TTL_DAYS``), so the TTL index removes them."""
    from app.models.pipeline import PipelineItem, ReviewKind, ReviewStatus

    now = now or datetime.utcnow()
    coll = PipelineItem.get_motor_collection()
    missing = {"kind": ReviewKind.NOT_IN_DATABASE.value, "status": ReviewStatus.PENDING.value,
               "expires_at": None}
    done = 0
    while True:
        docs = await coll.find(missing, {"_id": 1, "created_at": 1, "last_seen_at": 1}).limit(5000).to_list(5000)
        if not docs:
            return done
        ops = [UpdateOne({"_id": d["_id"]}, {"$set": {"expires_at": not_in_database_expiry(
                   d.get("last_seen_at") or d.get("created_at") or now)}}) for d in docs]
        done += (await coll.bulk_write(ops, ordered=False)).modified_count


async def dedupe_review_items(batch: int = 5000) -> dict:
    """Collapse reposted review items into one per (kind, mode, text, sender, group),
    keeping the newest, and delete photos no remaining item or order uses.

    Deletes first, so it works while the cluster is over its space quota and
    blocks writes; the occurrence counts on the kept items are written afterwards
    and are skipped (logged) if that write is still refused. AI decisions are
    left alone."""
    from app.models.pipeline import PipelineItem, ReviewKind

    coll = PipelineItem.get_motor_collection()

    def pipeline_for(group_name):
        # One WhatsApp group at a time: the Flex tier caps $group at 100 MB and
        # ignores allowDiskUse, and all items of the whole collection exceed that.
        return [
        {"$match": {"group_name": group_name, "kind": {"$ne": ReviewKind.AI_DECISION.value},
                    "text_key": {"$nin": [None, ""]}}},
        {"$group": {
            "_id": {"k": "$kind", "s": "$status", "m": "$mode", "t": "$text_key",
                    "p": "$sender_phone", "g": "$group_name"},
            "keep": {"$max": "$_id"},  # ObjectIds grow with insertion time: newest
            "ids": {"$push": "$_id"},
            "n": {"$sum": {"$ifNull": ["$occurrences", 1]}},
            "c": {"$sum": 1},
        }},
        {"$match": {"c": {"$gt": 1}}},
        {"$project": {"keep": 1, "ids": 1, "n": 1}},
        ]
    counts: list[tuple] = []
    candidate_images: set[str] = set()
    deleted = 0
    chunk: list = []

    async def flush():
        nonlocal deleted, chunk
        if not chunk:
            return
        async for d in coll.find({"_id": {"$in": chunk}, "image_id": {"$ne": None}}, {"image_id": 1}):
            candidate_images.add(d["image_id"])
        deleted += (await coll.delete_many({"_id": {"$in": chunk}})).deleted_count
        chunk = []

    for group_name in await coll.distinct("group_name") + [None]:
        # $group is a blocking stage: all results exist before the first delete.
        async for g in coll.aggregate(pipeline_for(group_name), allowDiskUse=True):
            chunk.extend(i for i in g["ids"] if i != g["keep"])
            counts.append((g["keep"], g["n"]))
            if len(chunk) >= batch:
                await flush()
    await flush()
    if not deleted:
        return {"deleted": 0, "images_deleted": 0}
    logger.warning("pipeline: removed %d duplicate review item(s) in %d group(s)", deleted, len(counts))

    images_deleted = await _delete_unused_images(candidate_images, batch)
    logger.warning("pipeline: removed %d photo(s) only duplicates used", images_deleted)

    for attempt in range(RECOVERY_RETRIES):
        try:
            for i in range(0, len(counts), 500):
                ops = [UpdateOne({"_id": k}, {"$set": {"occurrences": n}}) for k, n in counts[i:i + 500]]
                await coll.bulk_write(ops, ordered=False)
            break
        except Exception as exc:
            logger.warning("pipeline: writing repost counts failed (attempt %d): %s", attempt + 1, str(exc)[:200])
            await asyncio.sleep(RECOVERY_RETRY_SECONDS)
    return {"deleted": deleted, "images_deleted": images_deleted}


async def recover_interrupted_uploads(delay: float = RECOVERY_DELAY_SECONDS) -> dict:
    """At startup: uploads left ``processing`` by a stopped instance never finish on
    their own. Put them back in the queue (or mark them failed once they used up
    their attempts, so one upload that crashes the server cannot loop forever) and
    start the worker. Assumes a single backend instance."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    if delay:
        await asyncio.sleep(delay)
    # Waiting uploads start now: the cleanups below took 15-30 min and nothing was processed
    # meanwhile (Dec 2026). Uploads a stopped instance left "processing" follow after them.
    kick_processing()
    # The stale-upload sweep starts now too, not after the cleanups: its first pass (after
    # STALE_SWEEP_SECONDS) requeues what the previous instance left behind.
    _ensure_sweep(PipelineUpload, UploadStatus)
    # Before the worker starts adding items: collapse reposted review items
    # (delete-only first, so it also frees space while writes are blocked).
    try:
        await apply_review_retention()
    except Exception as exc:
        logger.warning("pipeline: review item retention failed: %s", str(exc)[:200])
    try:
        await dedupe_review_items()
    except Exception as exc:
        logger.warning("pipeline: review item cleanup failed: %s", str(exc)[:200])
    for attempt in range(RECOVERY_RETRIES):  # a write: waits for Atlas to see the freed space
        try:
            await set_missing_expiry()
            break
        except Exception as exc:
            logger.warning("pipeline: setting not-in-database expiry failed (attempt %d): %s",
                           attempt + 1, str(exc)[:200])
            await asyncio.sleep(RECOVERY_RETRY_SECONDS)
    # Atlas takes a while to notice space freed at startup; until then writes fail.
    for attempt in range(RECOVERY_RETRIES):
        try:
            return await _recover(PipelineUpload, UploadStatus)
        except Exception as exc:
            logger.warning("pipeline: startup recovery attempt %d failed: %s", attempt + 1, str(exc)[:200])
            await asyncio.sleep(RECOVERY_RETRY_SECONDS)
    return {"requeued": 0, "failed": 0}


async def _recover(PipelineUpload, UploadStatus) -> dict:
    """Requeue uploads left "processing" by an instance that is gone: not claimed here and without
    a heartbeat in the last STALE_AFTER_SECONDS (no heartbeat at all = claimed by older code).
    Uploads another live instance is still running (deploy overlap) keep their fresh heartbeat."""
    coll = PipelineUpload.get_motor_collection()
    abandoned = {
        "status": UploadStatus.PROCESSING.value,
        "_id": {"$nin": [ObjectId(i) for i in _claimed_here]},
        "$or": [{"heartbeat_at": None},
                {"heartbeat_at": {"$lt": datetime.utcnow() - timedelta(seconds=STALE_AFTER_SECONDS)}}],
    }
    gave_up = await coll.update_many(
        {**abandoned, "attempts": {"$gte": MAX_ATTEMPTS}},
        {"$set": {"status": UploadStatus.FAILED.value,
                  "error": "Interrupted by server restarts too often; not retried automatically"}},
    )
    requeued = await coll.update_many(abandoned, {"$set": {"status": UploadStatus.RECEIVED.value}})
    if gave_up.modified_count or requeued.modified_count:
        logger.warning("pipeline: recovery: %d abandoned upload(s) requeued, %d marked failed",
                       requeued.modified_count, gave_up.modified_count)
    kick_processing()
    _ensure_sweep(PipelineUpload, UploadStatus)
    return {"requeued": requeued.modified_count, "failed": gave_up.modified_count}


def _ensure_sweep(PipelineUpload, UploadStatus) -> None:
    """Start the periodic abandoned-upload sweep unless it already runs on this loop."""
    global _sweep_task
    if _sweep_task is None or _sweep_task.done() or _sweep_task.get_loop() is not asyncio.get_running_loop():
        _sweep_task = asyncio.create_task(_sweep_abandoned(PipelineUpload, UploadStatus))


async def _sweep_abandoned(PipelineUpload, UploadStatus) -> None:
    """After startup: an instance that stops later (the old one of a deploy) leaves uploads behind."""
    while True:
        await asyncio.sleep(STALE_SWEEP_SECONDS)
        try:
            await _recover(PipelineUpload, UploadStatus)
        except Exception as exc:
            logger.warning("pipeline: abandoned-upload sweep failed: %s", str(exc)[:200])


async def _process_claimed(upload) -> dict:
    from app.api.v1.endpoints.whatsapp import dispatch_new_listings_safe
    from app.models.pipeline import PipelineGroupState

    admin = await _admin_user()
    if not admin:
        raise RuntimeError("No admin user exists to attribute the automatic import to")

    state = await PipelineGroupState.find_one({"group_name": upload.group_name})
    if state is None:
        state = PipelineGroupState(group_name=upload.group_name)
        await state.insert()

    # A backfill holds messages behind the watermark that were never processed: all of them when it was
    # sent as one, those after its first attempt's start when it is a failed upload's retry.
    after = upload.processed_from if upload.backfill else state.last_message_at
    if after is None and not upload.backfill:
        # A group's first export holds its whole chat history (months, tens of thousands of
        # lines): one such run held a worker for hours and stalled every other group. Start
        # with the last FIRST_RUN_DAYS; older messages come in only as an explicit backfill.
        after = datetime.utcnow() - timedelta(days=FIRST_RUN_DAYS)
    upload.processed_from = after  # before anything can fail: a retry starts here
    chat_txt = (await _get(UPLOAD_BUCKET, upload.chat_gridfs_id)).decode("utf-8", errors="replace")
    filtered = await asyncio.to_thread(filter_new_messages, chat_txt, after)
    upload.processed_to = filtered["last"]
    upload.new_messages = filtered["count"]
    stats: dict[str, Any] = {"new_messages": filtered["count"], "modes": {}}
    if filtered["count"] == 0:
        stats["new_order_ids"] = []
        return stats

    # Reposts: a message this dealer already posted (any group, last SEEN_DAYS) is not parsed
    # again; its offers are only refreshed, like the import does for a repost.
    messages = split_messages(filtered["text"])
    keys = [message_key(m["sender"], m["body"]) for m in messages]
    seen = await _seen_keys([k for k in keys if k])
    # The same list arrives in 5-20 groups within minutes and the uploads run side by side: a
    # message another worker is parsing right now waits for that run instead of being parsed again.
    # With several pipeline processes the claim lives in MongoDB (pipeline_multi.claim_keys).
    cross = pipeline_multi.enabled()
    candidates = list(dict.fromkeys(k for k in keys if k and k not in seen))
    if cross:
        held_by_others = await pipeline_multi.claim_keys(candidates, str(upload.id))
        # A run that finished between our read of the seen messages and the claim: its messages are reposts now.
        seen |= await _seen_keys([k for k in candidates if k not in held_by_others])
    else:
        held_by_others = {k for k in candidates if k in _inflight}
    mine: dict[str, _Claim] = {}
    fresh, reposts, waits = [], [], []
    for m, k in zip(messages, keys):
        if k and k in seen:
            reposts.append(m)
        elif k and k not in mine and k in held_by_others:
            waits.append((m, k, _inflight.get(k)))
        else:
            fresh.append(m)
            if k and k not in mine:
                mine[k] = _Claim()
                if not cross:
                    _inflight[k] = mine[k]
    loaded: dict[str, Any] = {}
    new_ids: list[str] = []
    timing = stats.setdefault("timing", {})
    try:
        t = time.monotonic()
        stats["reposts_refreshed_offers"], reparse = await _refresh_reposts(reposts)
        timing["reposts"] = time.monotonic() - t
        if reparse:
            # An old offer these lines no longer support: read the message again instead of keeping it alive.
            again = {id(m) for m in reparse}
            reposts = [m for m in reposts if id(m) not in again]
            fresh = sorted(fresh + reparse, key=lambda m: m["ts"])
        stats["reposts_skipped"] = len(reposts)
        stats["reposts_reparsed"] = len(reparse)
        if fresh:
            new_ids += await _parse_and_route(upload, fresh, filtered["last"], admin, stats, loaded)
            await _remember(fresh)
        for c in mine.values():
            c.ok = True
    finally:
        # Never leave another worker waiting on a run that stopped.
        for k, c in mine.items():
            c.done.set()
            if _inflight.get(k) is c:
                del _inflight[k]
        if cross:
            # every key claimed above, also the ones found to be reposts after claiming
            await pipeline_multi.release_claims([k for k in candidates if k not in held_by_others], str(upload.id))

    stats["reposts_waited"] = len(waits)
    if waits:
        done_by_other, parse_now = [], []
        t = time.monotonic()
        if cross:
            # The other run saved its messages as seen before it released the claim; a claim that
            # is gone without that means the run failed or died, and this run reads the message.
            await pipeline_multi.wait_released([k for _, k, _ in waits], INFLIGHT_WAIT_SECONDS)
            done_keys = await _seen_keys([k for _, k, _ in waits])
            for m, k, _ in waits:
                (done_by_other if k in done_keys else parse_now).append(m)
        else:
            for m, _, claim in waits:
                try:
                    await asyncio.wait_for(claim.done.wait(), INFLIGHT_WAIT_SECONDS)
                except asyncio.TimeoutError:
                    pass
                (done_by_other if claim.ok else parse_now).append(m)
        timing["wait_other_runs"] = time.monotonic() - t
        refreshed, reparse = await _refresh_reposts(done_by_other)
        stats["reposts_refreshed_offers"] += refreshed
        again = {id(m) for m in reparse}
        parse_now = sorted(parse_now + reparse, key=lambda m: m["ts"])
        if parse_now:
            # The other run failed (or its reading no longer fits): read these lines here.
            new_ids += await _parse_and_route(upload, parse_now, filtered["last"], admin, stats, loaded)
        reposts += [m for m in done_by_other if id(m) not in again]
        fresh += parse_now

    # Watermark only moves after every message went through, and never back.
    await _advance_watermark(state, filtered["last"])
    await _remember(fresh + reposts)

    # One alert dispatch per import run, only for really new listings (spec §1.11).
    if new_ids:
        await dispatch_new_listings_safe(new_ids)
    stats["new_orders"] = len(new_ids)
    stats["new_order_ids"] = new_ids
    return stats


async def _parse_and_route(upload, msgs: list[dict], last: Optional[datetime], admin, stats: dict,
                           loaded: dict) -> list[str]:
    """Run the generator (WTS and WTB) on these messages and route its rows; returns new order ids.
    ``loaded`` keeps the media zip of the upload between calls."""
    text = "".join(l + "\n" for m in msgs for l in m["lines"])
    attachments = [a for m in msgs for l in m["lines"] for a in
                   ((x.group(1) or x.group(2) or "").strip() for x in _ATTACHED_RE.finditer(l)) if a]
    if "media_zip" not in loaded:
        loaded["media_zip"] = await _get(UPLOAD_BUCKET, upload.media_gridfs_id) if upload.media_gridfs_id else None
    media = await asyncio.to_thread(_extract_media, loaded["media_zip"], attachments)
    ref = last or datetime.utcnow()

    new_ids: list[str] = []
    timing = stats.setdefault("timing", {})
    stats["parsed"] = stats.get("parsed", 0) + len(msgs)
    for mode in MODES:
        t = time.monotonic()
        run_id, buckets = await _run_generator(text, media, upload.group_name, mode, ref, str(admin.id))
        timing[f"generator_{mode}"] = timing.get(f"generator_{mode}", 0.0) + time.monotonic() - t
        # Rows matched without the AI would land in review and the watermark would
        # move past them; wait for credit instead.
        _raise_if_ai_exhausted()
        upload.run_ids.setdefault(mode, run_id)
        ctx = {"group_name": upload.group_name, "upload_id": str(upload.id), "run_id": run_id, "timing": timing}
        t = time.monotonic()
        mode_stats = await route_rows(buckets, mode, ctx, media, admin)
        timing[f"route_{mode}"] = timing.get(f"route_{mode}", 0.0) + time.monotonic() - t
        new_ids.extend(mode_stats.pop("new_order_ids", []))
        prev = stats["modes"].get(mode)
        if prev is None:
            stats["modes"][mode] = mode_stats
        else:
            for k, v in mode_stats.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and isinstance(prev.get(k), (int, float)):
                    prev[k] += v
    return new_ids


async def _advance_watermark(state, last: Optional[datetime]) -> None:
    if last and (state.last_message_at is None or last > state.last_message_at):
        state.last_message_at = last
    state.last_upload_at = datetime.utcnow()
    state.uploads += 1
    await state.save()


async def _seen_keys(keys: list[str]) -> set[str]:
    from app.models.pipeline import PipelineSeenMessage

    if not keys:
        return set()
    now = datetime.utcnow()
    docs = await PipelineSeenMessage.get_motor_collection().find(
        {"key": {"$in": list(set(keys))}, "expires_at": {"$gt": now}}, {"key": 1}).to_list(None)
    return {d["key"] for d in docs}


async def _remember(messages: list[dict]) -> None:
    """Mark messages as parsed (after the run went through, so a failed run is retried)."""
    from app.models.pipeline import PipelineSeenMessage

    now = datetime.utcnow()
    ops = []
    for m in messages:
        k = message_key(m["sender"], m["body"])
        if k:
            ops.append(UpdateOne({"key": k}, {"$set": {"key": k, "sender": m["sender"], "last_at": m["ts"],
                                                       "expires_at": now + timedelta(days=SEEN_DAYS)}}, upsert=True))
    if ops:
        from pymongo.errors import BulkWriteError

        try:
            await PipelineSeenMessage.get_motor_collection().bulk_write(ops, ordered=False)
        except BulkWriteError as exc:
            # Two runs saving the same repost at once: one upsert loses the race on the unique key.
            # More processes make that likelier; trying again finds the document and updates it.
            if any(e.get("code") != 11000 for e in (exc.details or {}).get("writeErrors", [])):
                raise
            await PipelineSeenMessage.get_motor_collection().bulk_write(ops, ordered=False)


def _line_keys(text: Optional[str]) -> set[str]:
    """Comparable forms of a line: as written and as the generator normalises it."""
    from app.services.wtb_wts_service import _clean_message

    raw = text_key(text)
    if not raw:
        return set()
    return {raw, text_key(_clean_message(text or ""))} - {""}


async def _refresh_reposts(reposts: list[dict]) -> tuple[int, list[dict]]:
    """A reposted message refreshes the dealer's offers that came from its lines: post time,
    expiry, an expired offer comes back (same as the import does for a repost).

    Only an offer the line really supports is refreshed: its price (and a year the line writes)
    must still follow from the line. Otherwise the offer holds an old or wrong reading, the repost
    must not keep it alive, and the message goes back to the generator to be read again (the import
    then overwrites the offer with the new reading). A live offer refreshed less than
    ``REPOST_REFRESH_MIN_HOURS`` before the repost is left alone (hourly reposts in many groups cost
    about a million writes a day otherwise).

    An offer read by an older parser revision (``parser_rev``) is read again too, whatever its fields:
    the price/year check above misses a wrong month or condition and accepts a year written anywhere in
    a multi-line message (a neighbour's). It is stamped with the current revision when it is queued, so
    a line the new reading does not import again (review, held) is re-read once per revision, not on
    every hourly repost. Returns (refreshed offers, messages to re-parse)."""
    from app.core.config import settings
    from app.models.order import Order, OrderStatus
    from app.services import offer_lifecycle as lifecycle
    from app.services.parser_rev import PARSER_REV
    from app.services.wtb_wts_service import extract_phone_number

    reread_old_rev = bool(getattr(settings, "REPOST_REREAD_ON_PARSER_CHANGE", True))
    by_phone: dict[str, list[dict]] = {}
    for m in reposts:
        phone = extract_phone_number(m["sender"]) or ""
        if phone:
            by_phone.setdefault(phone, []).append(m)
    now = datetime.utcnow()
    min_gap = timedelta(hours=max(0.0, float(getattr(settings, "REPOST_REFRESH_MIN_HOURS", 0) or 0)))
    ops = []
    refreshed = 0  # ops also holds the parser_rev stamps of offers sent to be read again
    reparse: dict[int, dict] = {}
    for phone, msgs in by_phone.items():
        wanted: dict[str, tuple[datetime, dict]] = {}
        for m in msgs:
            for part in [m["body"], *m["body"].split("\n")]:
                for k in _line_keys(part):
                    if k not in wanted or m["ts"] >= wanted[k][0]:
                        wanted[k] = (m["ts"], m)
        docs = await covered_reads.read(
            Order.get_motor_collection(),
            {"whatsapp_phone": phone, "status": {"$in": [OrderStatus.ACTIVE.value, OrderStatus.EXPIRED.value]}},
            {"source_text": 1, "order_type": 1, "created_at": 1, "status": 1, "price": 1, "year": 1, "parser_rev": 1,
             "superseded_by": 1}, covered_reads.BY_DEALER)
        for o in docs:
            if o.get("superseded_by") is not None:  # not in the query: "is null" would load every offer
                continue
            hits = [wanted[k] for k in _line_keys(o.get("source_text")) if k in wanted]
            if not hits:
                continue
            ts, msg = max(hits, key=lambda h: h[0])
            if not lifecycle.reading_matches_line(o.get("price"), o.get("year"), o.get("source_text")):
                reparse[id(msg)] = msg
                continue
            if reread_old_rev and o.get("parser_rev") != PARSER_REV:
                reparse[id(msg)] = msg
                ops.append(UpdateOne({"_id": o["_id"]}, {"$set": {"parser_rev": PARSER_REV}}))
                continue
            if o.get("created_at") and ts <= o["created_at"]:
                continue
            if (o.get("status") == OrderStatus.ACTIVE.value and o.get("created_at")
                    and ts - o["created_at"] < min_gap):
                continue  # refreshed recently enough: the post time moves on a later repost
            refreshed += 1
            ops.append(UpdateOne({"_id": o["_id"]}, {"$set": {
                "created_at": ts, "updated_at": now, "last_seen_at": now,
                "expires_at": lifecycle.expires_at(o.get("order_type") or "sell", ts),
                "status": OrderStatus.ACTIVE.value}}))
    if ops:
        await Order.get_motor_collection().bulk_write(ops, ordered=False)
    return refreshed, sorted(reparse.values(), key=lambda m: m["ts"])


# --------------------------------------------------------------------------- #
# Daily report (spec §1.10)
# --------------------------------------------------------------------------- #

async def build_daily_report(since: datetime) -> dict:
    from app.models.order import Order
    from app.models.pipeline import (
        AliasStatus, AliasSuggestion, PipelineItem, PipelineUpload, ReviewKind, ReviewStatus, UploadStatus,
    )

    uploads = await PipelineUpload.find({"received_at": {"$gte": since}}).to_list()
    imported = await Order.find({"first_seen_at": {"$gte": since}, "match_method": {"$in": ["exact", "image", "ai"]}}).count()
    return {
        "since": since.isoformat(),
        "uploads": len(uploads),
        "groups": len({u.group_name for u in uploads}),
        "failed_uploads": sum(1 for u in uploads if u.status == UploadStatus.FAILED),
        "new_listings": imported,
        "ai_decisions": await PipelineItem.find({"kind": ReviewKind.AI_DECISION.value, "created_at": {"$gte": since}}).count(),
        "unsure_pending": await PipelineItem.find({"kind": ReviewKind.UNSURE.value, "status": ReviewStatus.PENDING.value}).count(),
        "alias_pending": await AliasSuggestion.find({"status": AliasStatus.PENDING.value}).count(),
        "not_in_database": await PipelineItem.find({"kind": ReviewKind.NOT_IN_DATABASE.value, "created_at": {"$gte": since}}).count(),
        "discarded": await PipelineItem.find({"kind": ReviewKind.DISCARDED.value, "created_at": {"$gte": since}}).count(),
    }


def report_recipients(admin_emails: list[Optional[str]], extra: Optional[str]) -> list[str]:
    """All admin emails plus the comma/semicolon-separated extra addresses,
    deduplicated case-insensitively, in that order."""
    out: list[str] = []
    seen: set[str] = set()
    for email in [*admin_emails, *re.split(r"[,;\s]+", extra or "")]:
        email = (email or "").strip()
        if email and "@" in email and email.lower() not in seen:
            seen.add(email.lower())
            out.append(email)
    return out


async def send_daily_report() -> dict:
    from app.core.config import settings
    from app.models.pipeline import PipelineReportState
    from app.models.user import User, UserRole
    from app.services import ai_budget
    from app.services.email import email_service

    state = await PipelineReportState.find_one({"key": "daily"})
    now = datetime.utcnow()
    since = state.last_sent_at if state and state.last_sent_at else now - timedelta(days=1)
    report = await build_daily_report(since)
    link = f"{settings.WEB_APP_URL.rstrip('/')}/admin/approval"
    lines = [
        f"Exports received: {report['uploads']} from {report['groups']} group(s)"
        + (f" ({report['failed_uploads']} failed)" if report["failed_uploads"] else ""),
        f"New listings imported: {report['new_listings']}",
        f"Imported by AI (check tab AI decisions): {report['ai_decisions']}",
        f"Waiting for you (Unsure): {report['unsure_pending']}",
        f"Alias suggestions waiting: {report['alias_pending']}",
        f"Not in database: {report['not_in_database']}",
        f"Discarded automatically: {report['discarded']}",
        f"AI spend: ${await ai_budget.spend_for((now - timedelta(days=1)).strftime('%Y-%m-%d')):.2f} yesterday, "
        f"${await ai_budget.spend_for(now.strftime('%Y-%m-%d')):.2f} today (UTC)",
    ]
    by_step = ai_budget.breakdown_line((await ai_budget.breakdown_for(now.strftime("%Y-%m-%d")))["by_step"])
    if by_step:
        lines.append(f"AI spend today by step: {by_step}")
    text = "WatchSphere daily pipeline report\n\n" + "\n".join(lines) + f"\n\nApproval page: {link}\n"
    html_body = (
        "<h2 style=\"margin:0 0 16px\">Daily pipeline report</h2><ul>"
        + "".join(f"<li>{line}</li>" for line in lines)
        + f"</ul><p><a href=\"{link}\">Open the approval page</a></p>"
    )
    html = email_service._get_email_template(html_body)
    admins = await User.find({"role": UserRole.ADMIN.value}).to_list()
    recipients = report_recipients([a.email for a in admins], settings.PIPELINE_REPORT_EXTRA_RECIPIENTS)
    sent = 0
    for email in recipients:
        if await email_service._send_email(
            email, "WatchSphere – daily pipeline report", html, text
        ):
            sent += 1
    if state is None:
        state = PipelineReportState(key="daily")
    state.last_sent_at = now
    await state.save()
    return {**report, "sent_to": sent, "link": link}


# --------------------------------------------------------------------------- #
# Storage cleanup (every few hours): the database must never fill up again
# --------------------------------------------------------------------------- #

STORAGE_CLEANUP_HOURS = 6
GENERATOR_FILE_DAYS = 1      # generator CSV / rows files: read within minutes of a run
UNUSED_IMAGE_HOURS = 6       # an approval image no item / order points to
# Dec 2026: the database filled up (Flex, 5 GB) and processing paused for days. These grow
# by ~150-200 MB a day and nothing ever removed them:
# parsed WhatsApp lines (extracted_watch_listings). 0.5-1.6 million a day since the pipeline keeps
# up (Dec 2026); 14 days of them were 6.7 million rows and half of all stored data.
EXTRACTED_LISTING_DAYS = 7
REVIEW_IMAGE_DAYS = 10       # approval photos in MongoDB, unless an active order shows them
# Unsure / AI-decision rows nobody reviewed (or reposted) this long. Was 7: after a backlog they were
# 1.4 million rows and 3 of 5.5 GB, more than the 5 GB Flex plan holds (Jan 2027).
REVIEW_ITEM_DAYS = 3


# Photo ids and links are always strings; "$type" is what makes the partial indexes usable.
HAS_PHOTO_ITEM = {"image_id": {"$type": "string", "$gt": ""}}
HAS_PHOTO_ORDER = {"source_image": {"$type": "string", "$gt": ""}}


async def _active_order_images(db) -> set[str]:
    """Approval photos an active order still shows: through its review row or its source_image."""
    from app.models.order import Order

    keep: set[str] = set()
    orders = Order.get_motor_collection()
    order_ids: dict[str, set[str]] = {}
    # Asked by photo only, so the small photo indexes answer (6,000 of a million items; with the order id or
    # the status in the query the database read nearly every item, for 15 minutes, Dec 2026).
    async for it in db["pipeline_items"].find(HAS_PHOTO_ITEM, {"image_id": 1, "order_id": 1}):
        if not it.get("order_id"):
            continue
        order_ids.setdefault(str(it["order_id"]), set()).add(str(it["image_id"]))
    ids = [ObjectId(i) for i in order_ids if ObjectId.is_valid(i)]
    for i in range(0, len(ids), 5000):
        async for o in orders.find({"_id": {"$in": ids[i:i + 5000]}, "status": "active"}, {"_id": 1}):
            keep.update(order_ids.get(str(o["_id"]), ()))
    async for o in orders.find(HAS_PHOTO_ORDER, {"source_image": 1, "status": 1}):
        if o.get("status") != "active":
            continue
        keep.update(re.findall(r"[0-9a-f]{24}", str(o["source_image"])))
    return keep


async def retention_cleanup(now: Optional[datetime] = None) -> dict:
    """Deletes only, never orders or price history:

    - ``extracted_watch_listings`` older than ``EXTRACTED_LISTING_DAYS``;
    - pending Unsure / AI-decision rows not seen for ``REVIEW_ITEM_DAYS`` (an AI decision's
      order stays, only the row to confirm it goes);
    - approval photos in MongoDB older than ``REVIEW_IMAGE_DAYS``, except those of active orders.
    """
    from app.models.order import Order
    from app.models.pipeline import PipelineItem, ReviewKind, ReviewStatus

    now = now or datetime.utcnow()
    db = Order.get_motor_collection().database
    out = {"extracted_listings": 0, "review_items": 0, "review_images": 0}

    cutoff = ObjectId.from_datetime(now - timedelta(days=EXTRACTED_LISTING_DAYS))
    while True:  # in batches: one huge delete_many holds the cluster for minutes
        docs = await db["extracted_watch_listings"].find({"_id": {"$lt": cutoff}}, {"_id": 1}).limit(10000).to_list(None)
        if not docs:
            break
        out["extracted_listings"] += (await db["extracted_watch_listings"].delete_many(
            {"_id": {"$in": [d["_id"] for d in docs]}})).deleted_count

    item_cut = now - timedelta(days=REVIEW_ITEM_DAYS)
    stale, images = await _delete_items({
        "kind": {"$in": [ReviewKind.UNSURE.value, ReviewKind.AI_DECISION.value]},
        "status": ReviewStatus.PENDING.value,
        "$or": [{"last_seen_at": {"$lt": item_cut}},
                {"last_seen_at": None, "created_at": {"$lt": item_cut}}],
    })
    out["review_items"] = stale
    if images:
        await _delete_unused_images(images)

    keep = await _active_order_images(db)
    old = [str(f["_id"]) async for f in db[f"{IMAGE_BUCKET}.files"].find(
        {"uploadDate": {"$lt": now - timedelta(days=REVIEW_IMAGE_DAYS)}}, {"_id": 1})]
    drop = [i for i in old if i not in keep]
    for image_id in drop:
        try:
            await _delete(IMAGE_BUCKET, image_id)
            out["review_images"] += 1
        except Exception as exc:
            logger.warning("pipeline: could not delete image %s: %s", image_id, exc)
    for i in range(0, len(drop), 5000):  # rows keep their text, the photo link goes
        await PipelineItem.get_motor_collection().update_many(
            {"image_id": {"$in": drop[i:i + 5000]}}, {"$set": {"image_id": None}})
    if any(out.values()):
        logger.warning("pipeline: retention removed %s", out)
    return out


async def storage_cleanup() -> dict:
    """Deletes only: old generator output files, approval images nothing references, upload files
    in Firebase that no waiting upload points to (left by a crash). Never orders, items or the
    files of uploads still waiting."""
    from app.models.order import Order
    from app.models.pipeline import PipelineItem, PipelineUpload, UploadStatus

    db = Order.get_motor_collection().database
    now = datetime.utcnow()
    out = {"generator_files": 0, "images": 0, "upload_files": 0}
    try:
        out.update(await retention_cleanup(now))
    except Exception as exc:
        logger.error("pipeline: retention cleanup failed: %s", str(exc)[:300])

    gen = _bucket("wtb_wts_files")
    async for f in db["wtb_wts_files.files"].find(
            {"uploadDate": {"$lt": now - timedelta(days=GENERATOR_FILE_DAYS)}}, {"_id": 1}):
        try:
            await gen.delete(f["_id"])
            out["generator_files"] += 1
        except Exception:
            pass

    ref: set[str] = set()
    async for d in PipelineItem.get_motor_collection().find(HAS_PHOTO_ITEM, {"image_id": 1}):
        ref.add(str(d["image_id"]))
    async for d in Order.get_motor_collection().find(HAS_PHOTO_ORDER, {"source_image": 1}):
        ref.update(re.findall(r"[0-9a-f]{24}", str(d["source_image"])))
        if FIREBASE_PREFIX in str(d["source_image"]):
            ref.add(str(d["source_image"]).split("/images/", 1)[-1])
    async for f in db[f"{IMAGE_BUCKET}.files"].find(
            {"uploadDate": {"$lt": now - timedelta(hours=UNUSED_IMAGE_HOURS)}}, {"_id": 1}):
        if str(f["_id"]) not in ref:
            await _delete(IMAGE_BUCKET, str(f["_id"]))
            out["images"] += 1

    fb = _firebase_bucket()
    if fb is not None:
        waiting = set()
        async for u in PipelineUpload.find({"status": {"$in": [UploadStatus.RECEIVED.value,
                                                               UploadStatus.PROCESSING.value,
                                                               UploadStatus.FAILED.value]}}):
            waiting.update(x for x in (u.chat_gridfs_id, u.media_gridfs_id) if x)
        cutoff = now - timedelta(days=2)

        def sweep(prefix: str, keep: set) -> int:
            n = 0
            for blob in fb.list_blobs(prefix=prefix):
                if FIREBASE_PREFIX + blob.name in keep:
                    continue
                if blob.time_created and blob.time_created.replace(tzinfo=None) < cutoff:
                    blob.delete()
                    n += 1
            return n

        try:
            out["upload_files"] = await asyncio.to_thread(sweep, f"pipeline/{UPLOAD_BUCKET}/", waiting)
            out["images"] += await asyncio.to_thread(sweep, f"pipeline/{IMAGE_BUCKET}/", ref)
        except Exception as exc:
            logger.warning("pipeline: Firebase cleanup failed: %s", exc)
    logger.info("pipeline: storage cleanup %s", out)
    return out


async def queue_poll_loop() -> None:
    """Worker: pick up uploads the API process queued (it no longer starts processing itself)."""
    from app.models.pipeline import PipelineUpload, UploadStatus

    coll = PipelineUpload.get_motor_collection()
    while True:
        await asyncio.sleep(QUEUE_POLL_SECONDS)
        try:
            if (_drain_task is None or _drain_task.done()) and _retry_task_idle() and await coll.find_one(
                    {"status": UploadStatus.RECEIVED.value, "attempts": {"$lt": MAX_ATTEMPTS}}, {"_id": 1}):
                kick_processing()
        except Exception as exc:
            logger.warning("pipeline: queue poll failed: %s", exc)


def _retry_task_idle() -> bool:
    """No paused-retry is waiting (processing paused for a reason; do not override it)."""
    return _retry_task is None or _retry_task.done()


async def storage_loop() -> None:
    """At startup: move waiting uploads' files out of MongoDB, then clean up every few hours."""
    try:
        await move_queued_files_to_storage()
    except Exception as exc:
        logger.error("pipeline: moving queued files failed: %s", exc)
    while True:
        # Expired generator / import files, one by one: thousands pile up between restarts. They ran
        # in app startup and held it (and the pipeline) back for 7 minutes (28 Dec 2026).
        try:
            from app.api.v1.endpoints.whatsapp import cleanup_expired_whatsapp_files
            from app.api.v1.endpoints.wtb_wts import _cleanup_all_expired

            await _cleanup_all_expired()
            await cleanup_expired_whatsapp_files()
        except Exception as exc:
            logger.error("pipeline: cleanup of expired files failed: %s", exc)
        try:
            await storage_cleanup()
        except Exception as exc:
            logger.error("pipeline: storage cleanup failed: %s", exc)
        await asyncio.sleep(STORAGE_CLEANUP_HOURS * 3600)
