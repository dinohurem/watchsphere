"""Automatic generator pipeline + approval page (generator spec §1, §2)."""
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel


class UploadStatus(str, Enum):
    RECEIVED = "received"      # durably stored, not processed yet
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"


class PipelineUpload(Document):
    """One chat export sent by the Mac mini (``_chat.txt`` + ``<group>_Medien.zip``)."""
    group_name: str
    chat_gridfs_id: str
    media_gridfs_id: Optional[str] = None
    chat_sha256: str
    chat_bytes: int = 0
    media_bytes: int = 0
    status: UploadStatus = UploadStatus.RECEIVED
    attempts: int = 0
    error: Optional[str] = None
    # Messages newer than this watermark were processed by this upload (backfill:
    # every message in the file).
    processed_from: Optional[datetime] = None
    processed_to: Optional[datetime] = None
    new_messages: int = 0
    run_ids: Dict[str, str] = Field(default_factory=dict)  # {"WTS": run_id, "WTB": run_id}
    stats: Dict[str, Any] = Field(default_factory=dict)
    # Re-sent export of messages the watermark already passed (an upload that was
    # dropped before it was processed): all its messages are processed, the
    # watermark never moves back, and it waits behind live uploads.
    backfill: bool = False
    received_at: datetime = Field(default_factory=datetime.utcnow)
    # Written when claimed and every minute while processing. An upload left "processing" with an
    # old (or no) heartbeat belongs to an instance that is gone and is put back in the queue.
    heartbeat_at: Optional[datetime] = None
    processed_at: Optional[datetime] = None

    class Settings:
        name = "pipeline_uploads"
        indexes = [
            "group_name",
            "status",
            "chat_sha256",
            [("received_at", -1)],
            # Pipeline status (polled every minute by the admin page): newest finished upload. With the plain
            # "status" index it read every finished upload (70k) for one, the Atlas query-targeting alert.
            [("status", 1), ("processed_at", -1)],
            [("status", 1), ("processed_to", -1)],
            # ... and its "processed in the last hour" count (a full scan of every upload, once a minute)
            [("processed_at", -1)],
        ]


class PipelineGroupState(Document):
    """Per-group watermark: every export contains the whole history, so only
    messages newer than ``last_message_at`` are run through the generator."""
    group_name: str
    last_message_at: Optional[datetime] = None
    last_upload_at: Optional[datetime] = None
    uploads: int = 0

    class Settings:
        name = "pipeline_group_state"
        indexes = [IndexModel([("group_name", ASCENDING)], unique=True)]


class ReviewKind(str, Enum):
    AI_DECISION = "ai_decision"          # tab 1: imported by the AI
    UNSURE = "unsure"                    # tab 2: waiting for an admin decision
    NOT_IN_DATABASE = "not_in_database"  # tab 4 source: archive for new-watch suggestions
    DISCARDED = "discarded"              # tab 5: auto-deleted after 30 days


class ReviewStatus(str, Enum):
    PENDING = "pending"
    RESOLVED = "resolved"


class PipelineItem(Document):
    """One generator row that did not go straight into the app (or was imported by AI)."""
    kind: ReviewKind
    status: ReviewStatus = ReviewStatus.PENDING
    mode: str = "WTS"  # WTS | WTB
    group_name: Optional[str] = None
    upload_id: Optional[str] = None
    run_id: Optional[str] = None

    source_text: Optional[str] = None
    # Normalised text — identical texts are grouped on the Unsure tab.
    text_key: Optional[str] = None
    image_id: Optional[str] = None  # GridFS id in the pipeline_images bucket
    sender_phone: Optional[str] = None
    message_at: Optional[datetime] = None
    # Dealers repost the same list every hour or so. A repost of a row that is
    # already waiting (same kind, mode, text, sender and group) bumps this counter
    # on the existing item instead of adding another one.
    occurrences: int = 1
    last_seen_at: Optional[datetime] = None

    # The generator's CSV row (German headers) + its candidates.
    row: Dict[str, Any] = Field(default_factory=dict)
    candidates: List[Dict[str, Any]] = Field(default_factory=list)
    reason: Optional[str] = None  # discard reason / why it is unsure

    # AI decision (tab 1)
    ai_ws_code: Optional[str] = None
    ai_reason: Optional[str] = None
    order_id: Optional[str] = None

    # Not-in-database archive: reference/brand guessed by the generator
    guessed_reference: Optional[str] = None
    guessed_brand: Optional[str] = None

    resolution: Optional[str] = None  # picked | not_in_catalog | discarded | corrected | confirmed
    resolved_ws_code: Optional[str] = None
    resolved_by: Optional[str] = None
    resolved_at: Optional[datetime] = None

    created_at: datetime = Field(default_factory=datetime.utcnow)
    # TTL: discarded rows disappear after 30 days; waiting not-in-database rows
    # 30 days after they were last seen (a repost pushes it out again).
    expires_at: Optional[datetime] = None

    class Settings:
        name = "pipeline_items"
        indexes = [
            # Storage clean-up (every 6 h): is a photo still used by a review item? Was a full scan (1.37M).
            # Partial: only the ~3 % of items that have a photo (the query states the same $type).
            IndexModel([("image_id", ASCENDING)], name="image_id_str",
                       partialFilterExpression={"image_id": {"$type": "string"}}),
            [("kind", 1), ("status", 1), ("created_at", -1)],
            [("kind", 1), ("text_key", 1)],
            # Atlas "Query Targeting" alerts (Dec 2026): these read 100k-700k items to return a few.
            # Retention of pending items by last post ($or with the created_at index above).
            [("kind", 1), ("status", 1), ("last_seen_at", 1)],
            # Distinct values of the pending items (summary counts, Unsure/AI tab filters): index only.
            [("kind", 1), ("status", 1), ("text_key", 1)],
            [("kind", 1), ("status", 1), ("group_name", 1)],
            [("kind", 1), ("status", 1), ("guessed_reference", 1)],
            # The daily duplicate clean-up lists the groups, then works one group at a time.
            "group_name",
            "guessed_reference",
            "order_id",
            IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0),
        ]


class AliasStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class AliasSuggestion(Document):
    """A new spelling found by the AI. Never added to a watch without approval."""
    alias: str
    alias_key: str  # lower-cased, whitespace-collapsed
    ws_code: str
    status: AliasStatus = AliasStatus.PENDING
    hits: int = 1  # how often the AI used this spelling
    examples: List[str] = Field(default_factory=list)  # up to 5 source texts
    created_at: datetime = Field(default_factory=datetime.utcnow)
    resolved_by: Optional[str] = None
    resolved_at: Optional[datetime] = None

    class Settings:
        name = "alias_suggestions"
        indexes = [
            IndexModel([("alias_key", ASCENDING), ("ws_code", ASCENDING)], unique=True),
            "status",
        ]


class PipelineSeenMessage(Document):
    """A dealer message that was already run through the generator. The same list arrives again
    hourly and in 10-20 groups; a copy seen in the last days is not parsed again, its offers are
    only refreshed (Nov 2026: parsing every copy left the queue hours behind)."""
    key: str
    sender: str = ""
    last_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None

    class Settings:
        name = "pipeline_seen_messages"
        indexes = [
            IndexModel([("key", ASCENDING)], unique=True),
            IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0),
        ]


class PipelineReportState(Document):
    """When the last daily report was sent (one row)."""
    key: str = "daily"
    last_sent_at: Optional[datetime] = None

    class Settings:
        name = "pipeline_report_state"
