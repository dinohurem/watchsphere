"""The replay harness: read-only guard, synthetic export and row -> offer mapping (no database)."""
import importlib.util
from datetime import datetime
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "replay_latest_exports.py"
_spec = importlib.util.spec_from_file_location("replay_latest_exports", _PATH)
replay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(replay)


def test_row_to_order_reads_the_generator_columns():
    row = {"WS-Code": "126710BLRO Oys", "Monat/Jahr": "11/26", "Zustand": "Unworn", "Preis": "192,000 HKD",
           "Nummer": "+85291234567", "Original Text": "126710blro oys n11 192k", "Bemerkungen": ""}
    o = replay.row_to_order(row, "WTS", 0)
    assert (o["price"], o["currency"], o["year"], o["watch_month"], o["condition"]) == (192000.0, "HKD", 2026, 11, "Unworn")
    assert o["order_type"] == "sell" and o["source_text"] == "126710blro oys n11 192k"
    o = replay.row_to_order({"WS-Code": "5711/1A", "Monat/Jahr": "2022", "Preis": "", "Zustand": ""}, "WTB", 1)
    assert (o["year"], o["watch_month"], o["price"], o["order_type"]) == (2022, None, None, "buy")


def test_synthetic_export_is_one_message_per_dealer_message():
    t = datetime(2026, 12, 5, 10, 15, 20)
    offers = [
        {"whatsapp_phone": "+85211", "source_text": "126710 hkd100k\n5711 hkd200k", "created_at": t, "source_group": "G1"},
        {"whatsapp_phone": "+85211", "source_text": "126710 hkd100k\n5711 hkd200k", "created_at": t, "source_group": "G1"},
        {"whatsapp_phone": "+85222", "source_text": "116500 hkd1", "created_at": t, "source_group": "G2"},
    ]
    out = replay.synthetic_export(offers)
    assert set(out) == {"G1", "G2"}
    assert out["G1"] == "[05.12.26, 10:15:20] +85211: 126710 hkd100k\n5711 hkd200k\n"


@pytest.mark.asyncio
async def test_write_guard_blocks_writes_and_skips_index_creation():
    from motor.motor_asyncio import AsyncIOMotorCollection

    saved = {n: getattr(AsyncIOMotorCollection, n) for n in replay.WRITE_METHODS if hasattr(AsyncIOMotorCollection, n)}
    try:
        replay.install_write_guard()
        col = AsyncIOMotorCollection.__new__(AsyncIOMotorCollection)
        for name in ("insert_one", "update_many", "delete_many", "bulk_write"):
            with pytest.raises(RuntimeError, match="read-only"):
                await getattr(col, name)({"x": 1})
        assert await col.create_indexes([]) == []
    finally:
        for n, f in saved.items():
            setattr(AsyncIOMotorCollection, n, f)
