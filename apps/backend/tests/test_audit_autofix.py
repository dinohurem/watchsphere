"""Automatic correction of the offers the daily audit flagged (app/services/audit_autofix.py).

RM055 and RM011: text and wrong values as in the audit emails of Dec 2026. Elegante: the same kind of error (price, year
and condition of the watch below it); the email shows only a part of the real message, so its neighbour is made up."""
import json
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from app.core.config import settings
from app.services import audit_autofix as af
from app.services import parser_audit as pa
from app.services import wtb_wts_service as svc

RM055 = ("🔥New 35-03 Tiffany 26y usdt:648000\n🔥Used 35-02 red 19y usdt:195000\n🔥New 74-02 white N8/25 usdt:685000\n"
         "🔥New 74-02 white 26y full set usdt:700000\n🔥Used rm055 white ceramics only watch usdt:265000")
RM011 = ("H.MOSER&CIE.\n▪6252-1200 N12/2026 270K HKD\n⚡Richard Miller\n"
         "⚡RM011White Demon White ceramic side rose gold only watch 2.4m HKD")
ELEGANTE = ("MTR.PCK05-004-079T\n2016y NOS\nHKD880K\nF.P.Journe Elegante Titalyt 48mm Black ELHT\nN12-2026\nUSDT198k\n"
            "Rolex 126500LN White\n2022y Used\nHKD1.62m")


def _w(ws_code, brand, reference, dial="", aliases=()):
    return json.dumps({"ws_code": ws_code, "brand": brand, "model": "", "reference": reference, "dial": dial,
                       "bracelet": "", "aliases": list(aliases), "oem_references": [], "list_prices": {},
                       "status": "active", "cover_image": ""})


CATALOG = "\n".join([
    _w("RM055 White Ceramic", "Richard Mille", "RM055", "White Ceramic"),
    _w("RM011 White Demon", "Richard Mille", "RM011", "White Demon"),
    _w("Elegante 48 Titalyt Black", "F.P.Journe", "ELHT", "Black", ["Elegante Titalyt 48mm Black"]),
    _w("126610LV", "Rolex", "126610LV"),
    _w("126500LN White", "Rolex", "126500LN", "White"),
])
WRONG = {
    "rm055": dict(ws_code="RM055 White Ceramic", reference="RM055", brand="Richard Mille", source_text=RM055,
                  price=265000, currency="USD", year=2026, watch_month=4, condition="Used"),
    "rm011": dict(ws_code="RM011 White Demon", reference="RM011", brand="Richard Mille", source_text=RM011,
                  price=2400000, currency="HKD", year=2026, watch_month=12, condition=None),
    "elegante": dict(ws_code="Elegante 48 Titalyt Black", reference="ELHT", brand="F.P. Journe", source_text=ELEGANTE,
                     price=1620000, currency="HKD", year=2022, watch_month=None, condition="Used"),
}


@pytest_asyncio.fixture
async def col(monkeypatch):
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.order import Order
    from app.models.parser_audit import ParserAuditReport
    from app.models.pipeline import PipelineReportState
    from app.models.user import User
    from app.services import fx, market_stats, price_flags, remark_rules

    client = AsyncMongoMockClient()
    await init_beanie(database=client["autofix_test"],
                      document_models=[Order, ParserAuditReport, PipelineReportState, User])
    index = await svc.build_watch_index(CATALOG)
    config = svc._ACTIVE_REMARK_CONFIG

    async def _index():
        return index

    async def _rates():
        return dict(fx.SEED_RATES)

    async def _config():
        return config

    async def _none(*a, **k):
        return None

    async def _pools(codes, rates):
        return {}

    monkeypatch.setattr(svc, "cached_watch_index", _index)
    monkeypatch.setattr(fx, "load_rates", _rates)
    monkeypatch.setattr(remark_rules, "load_remark_config", _config)
    monkeypatch.setattr(market_stats, "recompute_for_safe", _none)
    monkeypatch.setattr(price_flags, "_active_pools", _pools)
    yield client["autofix_test"]["orders"]


async def _insert(col, key, **kw):
    doc = {"order_type": "sell", "model": "x", "country_code": "HK", "user_id": "u", "status": "active",
           "whatsapp_phone": "+85255550100", "superseded_by": None, "parser_rev": "old", "remarks": None,
           "created_at": datetime.utcnow() - timedelta(hours=1), **WRONG[key], **kw}
    return (await col.insert_one(doc)).inserted_id


async def _run(how="apply"):
    return await af.run((await pa._audit(24, None))[1], how)


@pytest.mark.asyncio
async def test_leftover_values_of_the_old_parser_are_corrected(col):
    ids = {k: await _insert(col, k) for k in WRONG}
    result = await _run()
    assert result["written"] == 3, result
    got = {k: await col.find_one({"_id": i}) for k, i in ids.items()}
    for k in ("rm055", "rm011"):
        assert (got[k]["year"], got[k]["watch_month"], got[k]["price"]) == (None, None, WRONG[k]["price"])
        assert got[k]["condition"] == WRONG[k]["condition"]
    e = got["elegante"]
    assert (e["price"], e["currency"], e["year"], e["watch_month"], e["condition"]) == (198000, "USD", 2026, 12, None)
    assert e["usd_price"] == 198000 and e["status"] == "active"
    # nothing left for the next audit, and the old values are kept in the report
    assert (await _run())["flagged"] == 0
    before = next(c["before"] for c in result["changes"] if c["ws_code"].startswith("Elegante"))
    assert (before["price"], before["currency"], before["year"], before["condition"]) == (1620000, "HKD", 2022, "Used")


@pytest.mark.asyncio
async def test_dry_run_and_off_write_nothing(col):
    await _insert(col, "elegante")
    stored = await col.find_one({})
    result = await _run("dry_run")
    assert len(result["changes"]) == 1 and result["written"] == 0
    assert (await _run("off"))["changes"] == []
    assert await col.find_one({}) == stored


@pytest.mark.asyncio
@pytest.mark.parametrize("key,extra,reason", [
    ("elegante", {"price_approved": True}, "price_approved"),
    ("elegante", {"hand_edited_at": datetime(2026, 12, 20)}, "edited_by_hand"),
    ("rm055", {"date_from_photo": True}, "date_from_photo"),
    ("rm055", {"price": 111111}, None),                       # not its price either: see below
    ("rm055", {"currency": "HKD", "source_text": RM055.replace("usdt:265000", "265000")}, "other_fields_differ"),
])
async def test_a_persons_decision_and_unclear_offers_are_left_alone(col, key, extra, reason):
    await _insert(col, key, **extra)
    result = await _run()
    if reason is None:  # the stored amount is nowhere on the line, the new one is: the whole reading was wrong
        assert result["changes"][0]["after"]["price"] == 265000
        return
    assert result["skipped"] == {reason: 1}, result
    assert result["written"] == 0


def _flagged(**kw):
    return {"order_type": "sell", "ws_code": "126610LV", "reference": "126610LV", "brand": "Rolex", "price": 110000,
            "currency": "HKD", "year": 2021, "source_text": "126610LV 2023 hkd110k", **kw}


def _reading(**kw):
    return {"price": 110000, "currency": "HKD", "year": 2023, "watch_month": None, "year_raw": None,
            "condition": None, **kw}


def test_plan_needs_one_certain_reading_the_audit_accepts():
    codes = {"YEAR_NOT_IN_LINE"}
    assert af.plan(_flagged(), codes, [_reading()])[0] == {"year": 2023, "watch_month": None, "year_raw": None}
    assert af.plan(_flagged(), codes, []) == (None, "not_read")
    assert af.plan(_flagged(), codes, [_reading(), _reading(year=2022)]) == (None, "ambiguous")
    assert af.plan(_flagged(), codes, [_reading(year=2021)]) == (None, "same_reading")
    assert af.plan(_flagged(), codes, [_reading(year=2019)]) == (None, "audit_disagrees")
    assert af.plan(_flagged(), {"CURRENCY_MISMATCH"}, [_reading(year=2021, price=None)]) == (None, "no_price")


@pytest.mark.asyncio
async def test_an_offer_an_import_changed_during_the_run_is_not_overwritten(col, monkeypatch):
    oid = await _insert(col, "rm055")
    real = af.plan

    def racing(order, codes, readings):
        order["source_text"] += " "  # the stored text is not the one that was read any more
        return real(order, codes, readings)

    monkeypatch.setattr(af, "plan", racing)
    result = await _run()
    assert result["skipped"] == {"changed_meanwhile": 1} and result["written"] == 0
    doc = await col.find_one({"_id": oid})
    assert (doc["price"], doc["year"]) == (265000, 2026)


@pytest.mark.asyncio
async def test_too_many_corrections_at_once_change_nothing(col, monkeypatch):
    monkeypatch.setattr(settings, "PARSER_AUDIT_AUTOFIX_MAX", 2)
    for k in WRONG:
        await _insert(col, k)
    result = await _run()
    assert result["too_many"] and result["written"] == 0
    assert await col.count_documents({"year": None}) == 0
    assert "STOPPED" in af.email_lines(result)[0]


@pytest.mark.asyncio
async def test_a_suspicious_corrected_price_waits_for_approval(col, monkeypatch):
    from app.models.order import OrderStatus
    from app.services import price_flags

    async def hold(order, rates=None, pools=None):
        order.status, order.price_flag = OrderStatus.HELD, {"cause": "outlier"}

    monkeypatch.setattr(price_flags, "recheck_held", hold)
    await _insert(col, "elegante")
    result = await _run()
    doc = await col.find_one({})
    assert (doc["status"], doc["price"], doc["price_flag"]) == ("held", 198000, {"cause": "outlier"})
    assert "Approval page" in af.email_lines(result)[1]


@pytest.mark.asyncio
async def test_the_daily_run_reports_the_corrections(col, monkeypatch):
    mailed = []

    async def send(result):
        mailed.extend(pa.email_lines(result))
        return 1

    monkeypatch.setattr(pa, "send_email", send)
    assert settings.PARSER_AUDIT_AUTOFIX_MODE == "dry_run"  # nothing changes until it is switched on
    await _insert(col, "elegante")
    await pa.run_scheduled(datetime.utcnow().replace(hour=23, minute=59))
    text = "\n".join(mailed)
    assert "dry run, nothing was changed): 1 of 1" in text
    assert "1,620,000 HKD, 2022, Used → 198,000 USD, 12/2026, no condition" in text
    assert "[would be corrected]" in text
    from app.models.parser_audit import ParserAuditReport
    report = await ParserAuditReport.find_all().first_or_none()
    assert report.autofix["changes"][0]["after"]["price"] == 198000


@pytest.mark.asyncio
async def test_a_failed_correction_does_not_stop_the_audit_email(col, monkeypatch):
    mailed = []

    async def send(result):
        mailed.extend(pa.email_lines(result))
        return 1

    async def boom(findings):
        raise RuntimeError("catalog down")

    monkeypatch.setattr(pa, "send_email", send)
    monkeypatch.setattr(af, "run", boom)
    await _insert(col, "rm055")
    await pa.run_scheduled(datetime.utcnow().replace(hour=23, minute=59))
    assert any("Automatic correction failed" in line for line in mailed)


def test_an_import_clears_the_hand_edit_mark():
    from app.api.v1.endpoints.whatsapp import _apply_reading
    from app.models.order import Order

    order = Order.model_construct(hand_edited_at=datetime(2026, 12, 1), first_seen_at=None)
    _apply_reading(order, {"posted": datetime(2026, 12, 2), "price": 1.0}, "sell", datetime(2026, 12, 2))
    assert order.hand_edited_at is None
