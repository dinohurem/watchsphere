"""Compare two copies of the database before switching the app over (docs/FLEX_MIGRATION.md).

    python scripts/compare_databases.py

Asks for both connection strings without showing them, and only reads. Checks the number of documents
and the indexes of every collection, and whether the copy fits on Flex. Exit code 0 = the copy is complete.
Run it while nothing writes to the source: otherwise the counts differ.
"""
from __future__ import annotations

import sys
from getpass import getpass

FLEX_LIMIT_MIB = 5120  # uncompressed data plus indexes
SAFE_MIB = 4300        # leaves room for a few weeks of growth
# Not copied: generator output files, deleted after a day anyway.
SKIPPED = {"wtb_wts_files.files", "wtb_wts_files.chunks"}


def describe(db) -> dict[str, dict]:
    """{collection: {"count", "indexes"}}; indexes with everything that changes how they behave."""
    out = {}
    for name in db.list_collection_names():
        if name.startswith("system.") or name in SKIPPED:
            continue
        indexes = {}
        for index_name, spec in db[name].index_information().items():
            indexes[index_name] = (
                tuple(tuple(k) for k in spec["key"]), bool(spec.get("unique")), bool(spec.get("sparse")),
                spec.get("expireAfterSeconds"), repr(spec.get("partialFilterExpression")))
        out[name] = {"count": db[name].count_documents({}), "indexes": indexes}
    return out


def differences(source: dict[str, dict], target: dict[str, dict]) -> list[str]:
    """What the copy is missing or has different, one line each."""
    found = []
    for name, src in sorted(source.items()):
        dst = target.get(name)
        if dst is None:
            # An empty collection without indexes of its own carries nothing.
            if src["count"] or set(src["indexes"]) - {"_id_"}:
                found.append(f"{name}: missing ({src['count']} documents)")
            continue
        if src["count"] != dst["count"]:
            found.append(f"{name}: {src['count']} documents, copy has {dst['count']}")
        for index, spec in sorted(src["indexes"].items()):
            if index not in dst["indexes"]:
                found.append(f"{name}: index {index} missing")
            elif dst["indexes"][index] != spec:
                found.append(f"{name}: index {index} differs")
    return found


def main() -> int:
    from pymongo import MongoClient

    name = input("Database name [watchsphere]: ").strip() or "watchsphere"
    source = MongoClient(getpass("Source (M10) connection string: ").strip(), compressors="zlib")[name]
    target = MongoClient(getpass("Copy (Flex) connection string: ").strip(), compressors="zlib")[name]
    if source.client.address == target.client.address:
        print("Both connection strings point to the same server.")
        return 2

    src = describe(source)
    if not src:
        print(f"The source has no collections in '{name}'. Check the database name.")
        return 2
    problems = differences(src, describe(target))
    stats = target.command("dbStats")
    size = (stats["dataSize"] + stats["indexSize"]) / (1024 * 1024)
    print(f"{len(src)} collections, {sum(c['count'] for c in src.values())} documents in the source")
    print(f"Copy: {size:.0f} of {FLEX_LIMIT_MIB} MiB")
    if size > SAFE_MIB:
        problems.append(f"copy is {size:.0f} MiB; stay under {SAFE_MIB} so writes are not blocked soon")
    for line in problems:
        print("  PROBLEM", line)
    print("NOT OK: do not switch over" if problems else "OK: the copy is complete")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
