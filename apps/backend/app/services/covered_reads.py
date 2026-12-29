"""Reads of many offers that are answered by an index alone (``Order.Settings.indexes``).

The database's cache is a fifth of the data (Dec 2026), so loading whole offers for a few small fields
evicts everything else and comes from disk again next time. The index is named in the query: left to
itself the planner took an older index, and with it every offer, in one of four reads.

Results come sorted by id (the order the offers were stored in): where two offers tie, e.g. the same price
of the same dealer at the same time, the first one read counts.
"""
from __future__ import annotations

from pymongo.errors import OperationFailure

BY_WATCH = "price_checks_covering"
BY_DEALER = "dealer_lines_covering"


def _hint_unusable(exc: Exception) -> bool:
    """The index is not there yet ("hint provided does not correspond to an existing index", "bad hint") or
    the database cannot take a hint (mongomock). Anything else, a timeout for example, is a real error."""
    return not isinstance(exc, OperationFailure) or "hint" in str(exc).lower()


async def read(collection, query: dict, projection: dict, index: str) -> list[dict]:
    try:
        docs = await collection.find(query, projection, hint=index).to_list(None)
    except (OperationFailure, NotImplementedError, TypeError) as exc:
        if not _hint_unusable(exc):
            raise
        docs = await collection.find(query, projection).to_list(None)  # index not built yet
    return sorted(docs, key=lambda d: d["_id"])


def read_sync(collection, query: dict, projection: dict, index: str) -> list[dict]:
    """``read`` with a synchronous pymongo collection."""
    try:
        docs = list(collection.find(query, projection, hint=index))
    except (OperationFailure, NotImplementedError, TypeError) as exc:
        if not _hint_unusable(exc):
            raise
        docs = list(collection.find(query, projection))
    return sorted(docs, key=lambda d: d["_id"])
