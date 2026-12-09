"""PIPELINE_PROCESSES > 1 against a real MongoDB with real processes.

mongomock cannot show atomicity across processes, so these tests need a MongoDB server
(E2E_MONGO_URL, default mongodb://localhost:27033) and are skipped when none answers (CI). Every case
runs in fresh interpreters (tests/pipeline_e2e_support.py) on a throwaway database named
``wse2e_<random>`` that is dropped afterwards; no other database is touched.
"""
import json
import os
import subprocess
import tempfile
import sys
import uuid
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

URL = os.environ.get("E2E_MONGO_URL", "mongodb://localhost:27033")
BASE = (datetime.utcnow() - timedelta(days=3)).replace(microsecond=0).isoformat()
SUPPORT = str(Path(__file__).with_name("pipeline_e2e_support.py"))


def _mongo_up() -> bool:
    try:
        from pymongo import MongoClient

        MongoClient(URL, serverSelectionTimeoutMS=1000).admin.command("ping")
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _mongo_up(), reason=f"no MongoDB at {URL}")


@pytest.fixture
def dbname():
    name = f"wse2e_{uuid.uuid4().hex[:10]}"
    created = [name]
    yield lambda suffix="": (created.append(name + suffix) or name + suffix)
    from pymongo import MongoClient

    client = MongoClient(URL)
    for n in created:
        assert n.startswith("wse2e_")  # never anything else
        client.drop_database(n)


def run(*args, timeout=300) -> dict:
    # the same message times in every run, so two runs can be compared
    env = {**os.environ, "E2E_BASE": BASE}
    # stderr goes to a file: the children log every upload, and a full pipe would block them
    with tempfile.TemporaryFile("w+") as err:
        proc = subprocess.run([sys.executable, "-W", "ignore", SUPPORT, *map(str, args)],
                              stdout=subprocess.PIPE, stderr=err, text=True, timeout=timeout, env=env)
        err.seek(0)
        stderr = err.read()
    lines = [l for l in proc.stdout.splitlines() if l.startswith("E2E_RESULT ")]
    assert lines, f"no result (exit {proc.returncode}):\n{proc.stdout[-2000:]}\n{stderr[-3000:]}"
    return json.loads(lines[-1][len("E2E_RESULT "):])


def run_many(argsets) -> list[dict]:
    with ThreadPoolExecutor(len(argsets)) as pool:
        return list(pool.map(lambda a: run(*a), argsets))


def test_one_lease_never_has_two_holders_across_real_processes(dbname):
    name = dbname()
    results = run_many([("contend-leases", name, 150, seed) for seed in range(4)])
    assert [r["violations"] for r in results] == [0, 0, 0, 0]
    assert sum(r["held"] for r in results) == 600  # every process got it many times, never two at once


def test_a_message_claim_goes_to_exactly_one_process(dbname):
    name = dbname()
    results = run_many([("contend-claims", name, 400) for _ in range(4)])
    mine = [set(r["mine"]) for r in results]
    assert sum(len(m) for m in mine) == 400  # every key claimed ...
    assert len(set().union(*mine)) == 400    # ... by exactly one process


def _check(report: dict, rounds_total: int, strict_parse: bool = True) -> None:
    assert report["status"] == {"done": rounds_total}
    assert report["uploads_never_run"] == 0 and report["runs"] == rounds_total  # every upload exactly once
    assert report["runs_per_upload_max"] == 1 and report["attempts_max"] == 1
    assert report["group_overlaps"] == 0           # a group never ran twice at the same time
    assert report["group_order_violations"] == 0   # an older export of a group before a newer one
    assert report["orders"] == report["expected_unique_messages"]
    assert report["orders_missing"] == 0 and report["orders_extra"] == 0
    if strict_parse:
        # reposts in other groups were not parsed again. (The one-process path has a narrow window:
        # a run that reads the seen messages just before another run saves them parses a message twice.
        # The cross-process path re-reads them after claiming, so it has no such window.)
        assert report["orders_routed_more_than_once"] == 0
        assert report["messages_parsed_more_than_once"] == 0
    assert report["leases_left"] == 0 and report["claims_left"] == 0


def test_200_uploads_over_20_groups_with_4_processes_equal_one_process(dbname):
    single = run("run", dbname("_a"), 1, 8, 0, 20, 20, 10)
    multi = run("run", dbname("_b"), 4, 8, 0, 20, 20, 10)
    _check(single["report"], 200, strict_parse=False)
    _check(multi["report"], 200)
    assert len(multi["report"]["pids"]) > 1  # the work really was spread over several processes
    assert multi["report"]["orders_digest"] == single["report"]["orders_digest"]  # same orders
    assert multi["report"]["watermarks"] == single["report"]["watermarks"]        # same watermarks
    assert multi["children_still_running"] == 0  # idle children leave by themselves


def test_a_killed_child_loses_nothing(dbname):
    """SIGKILL one child while it works: its group lease and message claims are released at once, its
    upload is queued again, and the run still ends with every upload done once."""
    out = run("run", dbname(), 4, 8, 0, 80, 20, 5, 1.5)
    r = out["report"]
    assert out["killed"] is not None
    assert r["status"] == {"done": 100}
    assert r["group_overlaps"] == 0 and r["group_order_violations"] == 0
    assert r["orders_missing"] == 0 and r["orders_extra"] == 0
    assert r["leases_left"] == 0 and r["claims_left"] == 0
    assert r["attempts_max"] <= 2


def test_throughput_one_process_against_four(dbname, capsys):
    """CPU-heavy synthetic step (80 ms of pure Python in the event loop per export, like the generator
    step holding the GIL). Not the production load: see the PR for what this cannot show."""
    single = run("run", dbname("_a"), 1, 8, 0, 80, 20, 10)
    multi = run("run", dbname("_b"), 4, 8, 0, 80, 20, 10)
    _check(single["report"], 200, strict_parse=False)
    _check(multi["report"], 200)
    speedup = single["elapsed"] / multi["elapsed"]
    with capsys.disabled():
        print(f"\nthroughput: 1 process {200 / single['elapsed']:.1f} uploads/s ({single['elapsed']:.1f} s), "
              f"4 processes {200 / multi['elapsed']:.1f} uploads/s ({multi['elapsed']:.1f} s), speed-up {speedup:.2f}x")
    assert speedup > 1.8
