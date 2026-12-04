"""Matching rules inside a generator run: a rule's decision moves the row, and the pipeline
reads the rule id and the review flag from the row's _meta."""
import asyncio

import pytest

from app.services import matching_rules as mr
from app.services import wtb_wts_service as svc
from tests.test_generator_ws_quality_wiring import CATALOG, _no_ai  # noqa: F401


@pytest.fixture(autouse=True)
def _no_ai_verify(monkeypatch):
    async def none(items, watch_index, mode, timeout=None):
        return []
    monkeypatch.setattr(svc, "batch_ai_verify", none)

    async def peers(ws_codes, rates):
        return {}
    monkeypatch.setattr(svc, "_load_app_peers", peers)


def _run(monkeypatch, rules, line):
    async def load(extra_codes=()):
        return mr.RuleSet(rules=rules, watches={"5712/1r": {"ws_code": "5712/1R", "brand": "Patek Philippe",
                                                            "reference": "5712/1R-001"}},
                          rates={"USD": 1.0, "HKD": 7.8})
    hits = {}

    async def record(counts):
        hits.update(counts)
    monkeypatch.setattr(mr, "load_ruleset", load)
    monkeypatch.setattr(mr, "record_hits", record)
    txt = f"[05.11.26, 10:00:00] +852 6547 2600: {line}\n"
    result = asyncio.run(svc.process_generation(
        txt_content=txt, mode="WTS", ref_month=11, ref_year=2026, group_name="Test group",
        jsonl_content=CATALOG,
    ))
    return result["structured_rows"], hits


def test_review_rule_moves_a_matched_row_to_review(monkeypatch):
    rule = {"id": "pp-5712-swap", "priority": 5, "scope": {"ws_code": ["5712/1R"]},
            "when": {"text_any": ["swap"]}, "then": {"action": "review"}}
    rows, hits = _run(monkeypatch, [rule], "5712/1R swap 2024 2,100,000 HKD")
    assert not [r for r in rows["matched"] if r["WS-Code"] == "5712/1R"]
    review = [r for r in rows["needs_review"] if "pp-5712-swap" in (r.get("Review Reason") or "")]
    assert review and review[0]["_meta"]["rule_review"] is True and review[0]["_meta"]["rule_id"] == "pp-5712-swap"
    assert hits == {"pp-5712-swap": 1}


def test_no_rule_leaves_the_run_unchanged(monkeypatch):
    rows, hits = _run(monkeypatch, [], "5712/1R 2024 2,100,000 HKD")
    assert [r["WS-Code"] for r in rows["matched"]] == ["5712/1R"]
    assert rows["matched"][0]["_meta"]["rule_id"] is None and hits == {}
