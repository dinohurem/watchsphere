"""Matching in separate processes (PIPELINE_PARSE_PROCESSES) gives exactly the rows the thread gives.

Dec 2026: one Python process uses one core, and the matching loop of 8 parallel uploads kept the web
process's core busy, so every API request waited. Automatic runs now match in pool processes."""
import asyncio
import copy
import dataclasses
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest

from app.services import remark_rules
from app.services import wtb_wts_service as svc

HERE = Path(__file__).parent / "fixtures"
CHAT = (HERE / "generator_test_chat_4.txt").read_text()
CATALOG = (HERE / "generator_test_chat_4_catalog.jsonl").read_text()


def _spawn_pool():
    return ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))


def test_child_process_matches_like_the_thread_with_the_parents_remark_rules(monkeypatch):
    index = asyncio.run(svc.build_watch_index(CATALOG))
    messages = svc.parse_whatsapp_txt(CHAT)
    # Not the defaults: a child that ignored the parent's rules would fall back to them.
    no_remarks = dataclasses.replace(remark_rules.default_config(), rules=[])

    monkeypatch.setattr(svc, "_ACTIVE_REMARK_CONFIG", no_remarks)
    in_thread = svc._process_messages_sync(copy.deepcopy(messages), "WTS", index, "Test", 11, 2026, None, None)
    monkeypatch.setattr(svc, "_ACTIVE_REMARK_CONFIG", remark_rules.default_config())
    with_defaults = svc._process_messages_sync(copy.deepcopy(messages), "WTS", index, "Test", 11, 2026, None, None)
    assert with_defaults != in_thread  # the test can tell the configs apart

    token, blob = svc._index_blob(index)
    with _spawn_pool() as pool:
        args = (token, blob, no_remarks, messages, "WTS", "Test", 11, 2026, None)
        first = pool.submit(svc._process_messages_in_child, *args).result()
        second = pool.submit(svc._process_messages_in_child, *args).result()  # index kept in the child
    assert first == in_thread
    assert second == in_thread


@pytest.mark.parametrize("mode", ["WTS", "WTB"])
def test_process_generation_in_a_process_gives_the_threads_rows(monkeypatch, mode):
    async def none(*a, **k):
        return []

    async def no_peers(ws_codes, rates):
        return {}

    monkeypatch.setattr(svc, "batch_ai_match", none)
    monkeypatch.setattr(svc, "batch_ai_verify", none)
    monkeypatch.setattr(svc, "_load_app_peers", no_peers)

    def run(**kw):
        return asyncio.run(svc.process_generation(txt_content=CHAT, mode=mode, ref_month=11, ref_year=2026,
                                                  group_name="Test", **kw))

    in_thread = run(jsonl_content=CATALOG)  # admin-style run: matching in a thread

    index = asyncio.run(svc.build_watch_index(CATALOG))

    async def catalog_index():
        return index

    pool = _spawn_pool()
    submitted = []
    real_submit = pool.submit

    def counting_submit(fn, *a, **k):
        submitted.append(fn.__name__)
        return real_submit(fn, *a, **k)

    pool.submit = counting_submit
    monkeypatch.setattr(svc, "cached_watch_index", catalog_index)
    monkeypatch.setattr(svc, "_parse_pool", lambda: pool)
    try:
        in_process = run()  # automatic run: matching in the pool process
    finally:
        pool.shutdown()
    assert submitted == ["_process_messages_in_child"]
    assert in_process["rows"] == in_thread["rows"]
    assert sum(len(v) for v in in_process["rows"].values()) > 0


def test_a_dead_child_falls_back_to_the_thread(monkeypatch):
    from concurrent.futures.process import BrokenProcessPool

    async def none(*a, **k):
        return []

    async def no_peers(ws_codes, rates):
        return {}

    index = asyncio.run(svc.build_watch_index(CATALOG))

    async def catalog_index():
        return index

    class DeadPool:
        def submit(self, *a, **k):
            raise BrokenProcessPool("child killed")

    resets = []
    monkeypatch.setattr(svc, "batch_ai_match", none)
    monkeypatch.setattr(svc, "batch_ai_verify", none)
    monkeypatch.setattr(svc, "_load_app_peers", no_peers)
    monkeypatch.setattr(svc, "cached_watch_index", catalog_index)
    monkeypatch.setattr(svc, "_parse_pool", lambda: DeadPool())
    monkeypatch.setattr(svc, "_reset_parse_pool", lambda: resets.append(1))
    res = asyncio.run(svc.process_generation(txt_content=CHAT, mode="WTS", ref_month=11, ref_year=2026,
                                             group_name="Test"))
    assert resets == [1]
    assert sum(len(v) for v in res["rows"].values()) > 0
