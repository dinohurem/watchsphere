"""Two imports of the same dealer lines at the same moment (two groups, two processes).

A real MongoDB is needed (E2E_MONGO_URL, default mongodb://localhost:27033); skipped without one.
Each import loads the dealers' existing offers at its start, so before the fix both found nothing and
both inserted: one offer per import and dealer.
"""
import time

import pytest

from tests.test_pipeline_multi_e2e import URL, dbname, run_many  # noqa: F401  (fixture reuse)
from tests.test_pipeline_multi_e2e import _mongo_up

pytestmark = pytest.mark.skipif(not _mongo_up(), reason=f"no MongoDB at {URL}")

DEALERS = 120


def _race(dbname, decorations, conditions):
    name = dbname()
    start = time.time() + 6  # both interpreters are up and connected by then
    results = run_many([("race-import", name, DEALERS, start, f"Group {i}", d, c)
                        for i, (d, c) in enumerate(zip(decorations, conditions))])
    from pymongo import MongoClient

    col = MongoClient(URL)[name]["orders"]
    active = list(col.find({"status": "active"}, {"whatsapp_phone": 1}))
    per_dealer: dict = {}
    for o in active:
        per_dealer[o["whatsapp_phone"]] = per_dealer.get(o["whatsapp_phone"], 0) + 1
    return results, per_dealer


def test_same_line_from_two_groups_at_once_is_one_offer_per_dealer(dbname):
    results, per_dealer = _race(dbname, ["-", "-"], ["Unworn", "Unworn"])
    assert len(per_dealer) == DEALERS
    assert max(per_dealer.values()) == 1, f"{sum(v > 1 for v in per_dealer.values())} dealers have two offers: {results}"


def test_decorated_line_with_another_inferred_condition_at_once_is_one_offer_per_dealer(dbname):
    results, per_dealer = _race(dbname, ["💛", "🍬 "], ["Unworn", "Used"])
    assert len(per_dealer) == DEALERS
    assert max(per_dealer.values()) == 1, f"{sum(v > 1 for v in per_dealer.values())} dealers have two offers: {results}"


def test_three_groups_at_once(dbname):
    results, per_dealer = _race(dbname, ["-", "⭐", "🍬 "], ["Unworn", "Used", ""])
    assert len(per_dealer) == DEALERS and max(per_dealer.values()) == 1, results
