"""Matching rules admin API: JSONL import (preview / apply / idempotent), export round trip,
impact preview, apply to existing orders and undo."""
import json
from datetime import datetime

import pytest
import pytest_asyncio


@pytest_asyncio.fixture
async def db(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.matching_rule import MatchingRule, MatchingRuleHit
    from app.models.order import Order
    from app.models.user import User
    from app.models.watch import Watch, WatchStatus
    from app.services import fx

    client = AsyncMongoMockClient()
    await init_beanie(database=client["rules"], document_models=[Order, Watch, User, MatchingRule, MatchingRuleHit])

    async def rates(force=False):
        return {"USD": 1.0, "HKD": 7.8, "EUR": 0.9}

    monkeypatch.setattr(fx, "load_rates", rates)
    for code, ref in [("5990/1A Blue", "5990/1A-001"), ("5990/1A Grey", "5990/1A-011"),
                      ("15416CD", "15416CD"), ("15416CE", "15416CE")]:
        await Watch(brand="Patek Philippe" if "5990" in code else "Audemars Piguet", model="M", reference=ref,
                    ws_code=code, dealer_id="d", status=WatchStatus.ACTIVE).insert()
    return client


FILE = "\n".join(json.dumps(r) for r in [
    {"id": "pp-5990-1a-blue-year", "active": True, "priority": 100, "scope": {"reference": "5990/1A"},
     "when": {"text_none": ["blue", "grey"], "year_min": 2022}, "then": {"action": "assign", "ws_code": "5990/1A Blue"}},
    {"id": "ap-15416ce-not-cd", "active": True, "priority": 10, "scope": {"ws_code": ["15416CD"]},
     "when": {"text_any": ["15416ce"]}, "then": {"action": "forbid"}, "note": "CE is black ceramic"},
])


async def _order(code, text, year=None, status="active"):
    from app.models.order import Order, OrderStatus, OrderType

    o = Order(order_type=OrderType.SELL, brand="x", model="M", reference="r", ws_code=code, price=100_000,
              currency="HKD", user_id="u", country_code="HK", status=OrderStatus(status), year=year,
              source_text=text, created_at=datetime.utcnow())
    await o.insert()
    return o


@pytest.mark.asyncio
async def test_import_preview_apply_is_idempotent_and_exports_the_same(db):
    from app.api.v1.endpoints import matching_rules_admin as api

    body = api.ImportBody(content=FILE)
    prev = await api.import_preview(body, admin=None)
    assert prev["counts"] == {"new": 2, "updated": 0, "unchanged": 0, "error": 0}
    await api.import_apply(body, admin=None)
    again = await api.import_preview(body, admin=None)
    assert again["counts"]["unchanged"] == 2 and again["counts"]["new"] == 0
    export = (await api.export_rules(admin=None)).body.decode()
    rows = [json.loads(l) for l in export.splitlines()]
    assert {r["id"] for r in rows} == {"pp-5990-1a-blue-year", "ap-15416ce-not-cd"}
    assert (await api.import_preview(api.ImportBody(content=export), admin=None))["counts"]["unchanged"] == 2
    # switched off through the file
    off = FILE.replace('"active": true, "priority": 10,', '"active": false, "priority": 10,')
    res = await api.import_apply(api.ImportBody(content=off), admin=None)
    assert res["counts"]["updated"] == 1
    listed = await api.list_rules(q=None, ws_code=None, admin=None)
    assert {r["id"]: r["active"] for r in listed["rules"]}["ap-15416ce-not-cd"] is False


@pytest.mark.asyncio
async def test_import_errors_name_line_and_reason(db):
    from app.api.v1.endpoints import matching_rules_admin as api

    content = "\n".join([
        json.dumps({"id": "a", "scope": {"ws_code": ["NOPE"]}, "then": {"action": "forbid"}}),
        json.dumps({"id": "b", "scope": {"brand": "*"}, "then": {"action": "explode"}}),
        json.dumps({"scope": {"brand": "*"}, "then": {"action": "ignore"}}),
        json.dumps({"id": "d", "scope": {"reference": "5990/1A"}, "then": {"action": "assign", "ws_code": "5990/1A Red"}}),
        "{not json",
    ])
    res = await api.import_preview(api.ImportBody(content=content), admin=None)
    errs = {l["line"]: " ".join(l["errors"]) for l in res["lines"]}
    assert res["counts"]["error"] == 5
    assert "Unknown WS code in scope: NOPE" in errs[1]
    assert "Wrong action" in errs[2]
    assert "Missing field: id" in errs[3]
    assert "Unknown WS code in then: 5990/1A Red" in errs[4]
    assert "Not valid JSON" in errs[5]


@pytest.mark.asyncio
async def test_impact_apply_and_undo(db):
    from app.api.v1.endpoints import matching_rules_admin as api
    from app.models.order import Order

    await api.import_apply(api.ImportBody(content=FILE), admin=None)
    wrong = await _order("15416CD", "AP 15416CE 2025 full set")
    fine = await _order("15416CD", "AP 15416CD 2025 full set")
    grey = await _order("5990/1A Grey", "5990/1A 2023 n4", year=2023)
    rule = next(json.loads(l) for l in FILE.splitlines() if "15416ce" in l)
    imp = await api.impact_preview(api.ImpactBody(rule=rule), admin=None)
    assert imp["count"] == 1 and imp["orders"][0]["order_id"] == str(wrong.id)

    assert (await api.impact_apply("ap-15416ce-not-cd", admin=None))["held"] == 1
    assert (await Order.get(wrong.id)).status.value == "held"
    assert (await Order.get(fine.id)).status.value == "active"
    assert (await api.impact_apply("pp-5990-1a-blue-year", admin=None))["moved"] == 1
    moved = await Order.get(grey.id)
    assert moved.ws_code == "5990/1A Blue" and moved.match_rule_id == "pp-5990-1a-blue-year"
    assert moved.reference == "5990/1A-001"

    assert (await api.impact_undo("ap-15416ce-not-cd", admin=None))["restored"] == 1
    assert (await Order.get(wrong.id)).status.value == "active"
    assert (await api.impact_undo("pp-5990-1a-blue-year", admin=None))["restored"] == 1
    back = await Order.get(grey.id)
    assert back.ws_code == "5990/1A Grey" and back.match_rule_id is None

    listed = await api.list_rules(q=None, ws_code="15416CD", admin=None)
    assert [r["id"] for r in listed["rules"]] == ["ap-15416ce-not-cd"]
    assert listed["rules"][0]["hits_7d"] == 1


def test_catalog_import_and_export_carry_the_watch_limits():
    from app.services import catalog_admin as ca

    row = ca.normalize_row({"id": "x", "produced_from": "2021", "produced_until": None,
                            "price_floor": "70,000", "price_ceiling": ""})
    assert not row.errors
    assert row.values == {"produced_from": 2021, "produced_until": None, "price_floor": 70000.0, "price_ceiling": None}
    assert ca.normalize_row({"produced_from": "soon"}).errors == ["produced_from: expected a year"]
    changes = ca.compute_changes({"produced_from": None, "price_floor": 50000.0}, row.values)
    assert changes == {"produced_from": 2021, "price_floor": 70000.0}
    rec = ca.export_record({"id": "x", "produced_from": 2021, "price_floor": 70000.0})
    assert rec["produced_from"] == 2021 and rec["price_floor"] == 70000 and rec["produced_until"] is None
    assert "price_ceiling" in ca.csv_header()
