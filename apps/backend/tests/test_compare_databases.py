"""scripts/compare_databases.py: what counts as an incomplete copy."""
import mongomock

from scripts.compare_databases import describe, differences


def _db(n=2, index=True, unique=True):
    db = mongomock.MongoClient()["watchsphere"]
    if n:
        db["orders"].insert_many([{"_id": i, "dedupe_key": str(i)} for i in range(n)])
    if index:
        db["orders"].create_index("dedupe_key", name="dedupe_key_unique", unique=unique)
    return db


def test_a_full_copy_has_no_differences():
    assert differences(describe(_db()), describe(_db())) == []


def test_missing_documents_are_found():
    assert differences(describe(_db(3)), describe(_db(2))) == ["orders: 3 documents, copy has 2"]


def test_a_missing_or_different_index_is_found():
    assert differences(describe(_db()), describe(_db(index=False))) == ["orders: index dedupe_key_unique missing"]
    assert differences(describe(_db()), describe(_db(unique=False))) == ["orders: index dedupe_key_unique differs"]


def test_a_missing_collection_is_found_but_generator_files_are_not_copied():
    source = _db()
    source["wtb_wts_files.chunks"].insert_one({"n": 0})
    empty = mongomock.MongoClient()["watchsphere"]
    assert differences(describe(source), describe(empty)) == ["orders: missing (2 documents)"]
