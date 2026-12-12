"""Revision of the dealer-line parser: a short hash of the generator's source files.

Every imported offer stores the revision that read its line (``Order.parser_rev``). A repost of a line
read by an older revision goes back to the generator once (pipeline._refresh_reposts), so a parser fix
reaches the live offers dealers keep reposting instead of the repost keeping the old reading alive
for good (audit of 12 Dec 2026: most findings were offers read before the fixes of #156).

Derived from the source, not bumped by hand: a fix nobody remembers to tag is still picked up.
A file that cannot be read gives a fixed revision, so a broken deploy never re-reads everything.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_SERVICES = Path(__file__).resolve().parent
# The modules that turn a dealer line into a reading (price, year/month, condition, remarks).
_SOURCES = ("wtb_wts_service.py", "ws_quality/*.py")


def compute(root: Path = _SERVICES) -> str:
    h = hashlib.sha256()
    files = sorted(p for pattern in _SOURCES for p in root.glob(pattern))
    if not files:
        return "unknown"
    try:
        for p in files:
            h.update(p.relative_to(root).as_posix().encode())
            h.update(p.read_bytes())
    except OSError as exc:
        logger.warning("parser revision: cannot read the parser sources: %s", exc)
        return "unknown"
    return h.hexdigest()[:12]


PARSER_REV = compute()


def is_current(rev) -> bool:
    return rev == PARSER_REV
