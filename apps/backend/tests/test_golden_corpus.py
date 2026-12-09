"""Golden regression corpus for the WTS/WTB parser (release check).

tests/fixtures/golden/corpus.jsonl holds real dealer messages of the live imports of 8-9 Dec 2026 (phone numbers
replaced; the country code is kept), each with the rows a human checked line by line against the dealer's text: watch (WS code), price and
currency, month/year, condition, and where the row goes (matched = imported straight away, needs_review,
not_in_database, discarded). tests/fixtures/golden/catalog.jsonl.gz is the catalogue of that day (all 9,4k watches),
so variant, dial and alias choices are tested the way production makes them.

A parser change that moves one of these rows fails here. When a change is right and a row has to move, check the
dealer's line again, then change the expectation in corpus.jsonl (never loosen the test). New real lines found
wrong in production are added with the fix.

Case format (one JSON object per line):
  id, side ("WTS" | "WTB"), message (the lines of one dealer message), expect: [{line, bucket, ws_code, price,
  month_year, condition}] where `line` is a text that occurs in the row's own line (first match); missing keys are
  not checked.

The corpus and catalogue are production data and are NOT in git. Set WS_GOLDEN_DIR to the folder holding
corpus.jsonl and catalog.jsonl.gz (default: tests/fixtures/golden, git-ignored); without them these tests skip.
"""
import asyncio
import gzip
import json
import os
from pathlib import Path

import pytest

from app.services import wtb_wts_service as svc

FIX = Path(os.environ.get("WS_GOLDEN_DIR") or Path(__file__).parent / "fixtures" / "golden")
if not ((FIX / "corpus.jsonl").is_file() and (FIX / "catalog.jsonl.gz").is_file()):
    pytest.skip(f"golden corpus not found in {FIX} (set WS_GOLDEN_DIR)", allow_module_level=True)
BUCKETS = ("matched", "needs_review", "not_in_database", "discarded", "aftermarket")


def _cases():
    return [json.loads(l) for l in (FIX / "corpus.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


CASES = _cases()


def _phone(i: int) -> str:
    """The dealer's country code decides what a bare "$" is, so each case keeps the one of the real dealer."""
    return f"+{CASES[i].get('cc', '852')}9000{i:04d}"


@pytest.fixture(scope="module")
def results():
    """{side: {case index: {bucket: [rows]}}} - every case runs as its own dealer in ONE generator run."""
    mp = pytest.MonkeyPatch()
    cases = CASES
    text = gzip.open(FIX / "catalog.jsonl.gz", "rt", encoding="utf-8").read()
    loop = asyncio.new_event_loop()
    index = loop.run_until_complete(svc.build_watch_index(text))

    async def build(_jsonl=None):
        return index

    async def none(*a, **k):
        return []

    async def no_peers(ws_codes, rates):
        return {}

    mp.setattr(svc, "build_watch_index", build)
    mp.setattr(svc, "batch_ai_match", none)
    mp.setattr(svc, "batch_ai_verify", none)
    mp.setattr(svc, "_load_app_peers", no_peers)
    out: dict = {}
    try:
        for side in ("WTS", "WTB"):
            chat = []
            for i, c in enumerate(cases):
                if c["side"] != side:
                    continue
                lines = c["message"].split("\n")
                stamp = f"[08.12.26, {10 + i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}]"
                chat.append(f"{stamp} {_phone(i)}: {lines[0]}")
                chat.extend(lines[1:])
            r = loop.run_until_complete(svc.process_generation(
                txt_content="\n".join(chat) + "\n", mode=side, ref_month=12, ref_year=2026,
                group_name="Golden group", jsonl_content="golden"))
            by_case: dict = {}
            for bucket in BUCKETS:
                for row in r["rows"].get(bucket, []):
                    phone = (row.get("Nummer") or "").replace(" ", "")
                    by_case.setdefault(phone, {}).setdefault(bucket, []).append(row)
            out[side] = by_case
        yield out
    finally:
        mp.undo()
        loop.close()


def _find(rows_by_bucket: dict, line: str):
    for bucket in BUCKETS:
        for row in rows_by_bucket.get(bucket, []):
            if line in (row.get("Original Text") or ""):
                return bucket, row
    return None, None


def test_corpus_is_big_enough():
    assert sum(len(c["expect"]) for c in CASES) >= 300


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_golden_case(case, results):
    by_phone = results[case["side"]].get(_phone(CASES.index(case)), {})
    for exp in case["expect"]:
        bucket, row = _find(by_phone, exp["line"])
        where = f"{case['id']} line {exp['line']!r}"
        if exp["bucket"] == "dropped":
            assert row is None, f"{where}: expected no row at all, got {bucket}: {row.get('WS-Code')}"
            continue
        assert row is not None, f"{where}: no row produced (expected {exp['bucket']})"
        assert bucket == exp["bucket"], f"{where}: went to {bucket} ({row.get('Review Reason')}), expected {exp['bucket']}"
        if "ws_code" in exp:
            assert (row.get("WS-Code") or "") == exp["ws_code"], f"{where}: watch {row.get('WS-Code')!r}"
        if "price" in exp:
            assert (row.get("Preis") or "") == exp["price"], f"{where}: price {row.get('Preis')!r}"
        if "month_year" in exp:
            assert (row.get("Monat/Jahr") or "") == exp["month_year"], f"{where}: date {row.get('Monat/Jahr')!r}"
        if "condition" in exp:
            assert (row.get("Zustand") or "") == exp["condition"], f"{where}: condition {row.get('Zustand')!r}"
