"""A small MongoDB TTL cache for model answers (AI matching and image analysis).

Same design as the review and verification caches: one document per key, ``expires_at`` with a TTL
index (``expireAfterSeconds=0``) so the collection empties itself after CACHE_DAYS, and a hit extends
the expiry so a list the dealers repost every hour stays cached. State lives in MongoDB only, so the
4 worker processes share it. Nothing here ever raises into the caller: a cache that is down is a
cache that misses, never a failed run.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

CACHE_DAYS = 14


class AnswerCache:
    def __init__(self, collection_name: str, label: str):
        self.collection_name = collection_name
        self.label = label
        self._index_ready = False  # only avoids re-issuing an idempotent create_index

    def reset(self) -> None:
        self._index_ready = False

    def _collection(self):
        from app.models.watch import Watch

        return Watch.get_motor_collection().database[self.collection_name]

    async def get_many(self, keys: list[str]) -> dict[str, Any]:
        """{key: stored value} of the live entries; their expiry is pushed out again."""
        if not keys:
            return {}
        try:
            coll = self._collection()
            if not self._index_ready:
                await coll.create_index("expires_at", expireAfterSeconds=0)
                await coll.create_index("key", unique=True)
                self._index_ready = True
            now = datetime.utcnow()
            out: dict[str, Any] = {}
            async for d in coll.find({"key": {"$in": list(set(keys))}, "expires_at": {"$gt": now}}):
                out[d["key"]] = d["value"]
            if out:
                await coll.update_many({"key": {"$in": list(out)}},
                                       {"$set": {"expires_at": now + timedelta(days=CACHE_DAYS)}})
            return out
        except Exception as e:
            logger.warning("%s cache unavailable: %s", self.label, e)
            return {}

    async def put_many(self, values: dict[str, Any]) -> None:
        if not values:
            return
        try:
            from pymongo import UpdateOne

            expires = datetime.utcnow() + timedelta(days=CACHE_DAYS)
            await self._collection().bulk_write(
                [UpdateOne({"key": k}, {"$set": {"key": k, "value": v, "expires_at": expires}}, upsert=True)
                 for k, v in values.items()],
                ordered=False,
            )
        except Exception as e:
            logger.warning("%s cache not saved: %s", self.label, e)
