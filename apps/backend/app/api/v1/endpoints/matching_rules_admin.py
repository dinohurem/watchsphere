"""Admin API for the matching rules page (Kenan's spec, Dec 2026).

Mounted at /api/v1/admin/matching-rules. Rules are read and written in the JSONL shape of the
spec ({"id", "active", "priority", "name", "note", "scope", "when", "then"}), so an exported file
can be edited and uploaded again.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ValidationError

from app.core.deps import get_current_admin_user
from app.models.matching_rule import MatchingRule, MatchingRuleHit, RuleScope, RuleThen, RuleWhen
from app.models.order import Order, OrderStatus
from app.models.user import User
from app.services import matching_rules as mr

router = APIRouter()

IMPACT_SCAN_LIMIT = 200_000
IMPACT_LIST_LIMIT = 200
_RULE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")


# ------------------------------------------------------------- conversion ---- #

def rule_to_dict(rule: MatchingRule) -> dict:
    """The rule in the JSONL format of the spec (empty fields left out)."""
    out: dict[str, Any] = {"id": rule.rule_id, "active": rule.active, "priority": rule.priority}
    if rule.name:
        out["name"] = rule.name
    out["scope"] = rule.scope.model_dump(exclude_none=True, exclude_defaults=True)
    out["when"] = rule.when.model_dump(exclude_none=True, exclude_defaults=True)
    out["then"] = rule.then.model_dump(exclude_none=True)
    if rule.note:
        out["note"] = rule.note
    return out


async def _catalog_codes() -> dict[str, str]:
    from app.models.watch import Watch

    out = {}
    async for w in Watch.get_motor_collection().find({}, {"ws_code": 1}):
        code = (w.get("ws_code") or "").strip()
        if code:
            out[code.lower()] = code
    return out


def parse_rule(data: Any, catalog: dict[str, str]) -> tuple[Optional[dict], list[str]]:
    """Validate one rule (dict from JSON). Returns (normalised fields, errors)."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return None, ["Not a JSON object"]
    rid = str(data.get("id") or "").strip()
    if not rid:
        errors.append("Missing field: id")
    elif not _RULE_ID_RE.match(rid):
        errors.append("id may only use letters, digits and . _ : - (max 100)")
    then = data.get("then")
    if not isinstance(then, dict) or not then.get("action"):
        errors.append("Missing field: then.action")
        then = {}
    action = str(then.get("action") or "").lower()
    if then and action not in mr.ACTIONS:
        errors.append(f"Wrong action '{then.get('action')}' (use {', '.join(mr.ACTIONS)})")
    try:
        scope = RuleScope(**(data.get("scope") or {}))
        when = RuleWhen(**(data.get("when") or {}))
        then_m = RuleThen(**{**then, "action": action or "review"})
    except (ValidationError, TypeError) as exc:
        first = exc.errors()[0] if isinstance(exc, ValidationError) else {"loc": (), "msg": str(exc)}
        loc = ".".join(str(p) for p in first.get("loc", ()))
        return None, errors + [f"{loc}: {first.get('msg')}" if loc else str(first.get("msg"))]
    if isinstance((data.get("scope") or {}).get("ws_code"), str):
        scope.ws_code = [data["scope"]["ws_code"]]
    if not scope.ws_code and not (scope.reference or "").strip() and not (scope.brand or "").strip():
        errors.append("Missing scope: ws_code, reference or brand")
    if when.side and when.side.upper() not in ("WTS", "WTB"):
        errors.append("when.side must be WTS or WTB")
    unknown = [c for c in scope.ws_code if c.strip().lower() not in catalog]
    if unknown:
        errors.append(f"Unknown WS code in scope: {', '.join(unknown)}")
    scope.ws_code = [catalog.get(c.strip().lower(), c.strip()) for c in scope.ws_code]
    if action == "assign":
        target = (then_m.ws_code or "").strip()
        if not target:
            errors.append("assign needs then.ws_code")
        elif target.lower() not in catalog:
            errors.append(f"Unknown WS code in then: {target}")
        else:
            then_m.ws_code = catalog[target.lower()]
    if action == "by_price" and len(scope.ws_code) < 2:
        errors.append("by_price needs at least two WS codes in scope.ws_code")
    if action == "forbid" and not scope.ws_code:
        errors.append("forbid needs the forbidden WS code(s) in scope.ws_code")
    if then_m.tolerance is not None and not (0 < then_m.tolerance <= 100):
        errors.append("then.tolerance must be between 0 and 100 (percent)")
    if action != "by_price":
        then_m.tolerance = None
    if action != "assign":
        then_m.ws_code = None
    try:
        priority = int(data.get("priority", 100))
    except (TypeError, ValueError):
        errors.append("priority must be a number")
        priority = 100
    active = data.get("active", True)
    if not isinstance(active, bool):
        errors.append("active must be true or false")
    if errors:
        return None, errors
    return {
        "rule_id": rid,
        "name": (data.get("name") or None),
        "active": active,
        "priority": priority,
        "note": (data.get("note") or None),
        "scope": scope,
        "when": when,
        "then": then_m,
    }, []


def _same(rule: MatchingRule, fields: dict) -> bool:
    return all(
        (getattr(rule, k).model_dump() if hasattr(getattr(rule, k), "model_dump") else getattr(rule, k))
        == (v.model_dump() if hasattr(v, "model_dump") else v)
        for k, v in fields.items()
    )


async def _hits_7d() -> dict[str, int]:
    since = (datetime.utcnow() - timedelta(days=6)).strftime("%Y-%m-%d")
    out: dict[str, int] = {}
    async for h in MatchingRuleHit.get_motor_collection().find({"day": {"$gte": since}}):
        out[h["rule_id"]] = out.get(h["rule_id"], 0) + int(h.get("hits") or 0)
    return out


# ------------------------------------------------------------------ list ---- #

@router.get("")
async def list_rules(
    q: Optional[str] = None,
    ws_code: Optional[str] = Query(default=None, description="Rules with this watch in scope or as target"),
    admin: User = Depends(get_current_admin_user),
) -> Any:
    rules = await MatchingRule.find_all().sort([("priority", 1), ("rule_id", 1)]).to_list()
    hits = await _hits_7d()
    out = []
    needle = (q or "").strip().lower()
    code = (ws_code or "").strip().lower()
    for r in rules:
        d = rule_to_dict(r)
        if needle and needle not in json.dumps(d, ensure_ascii=False).lower():
            continue
        if code:
            ref = mr.normalize(r.scope.reference).strip()
            in_scope = code in [c.lower() for c in r.scope.ws_code] \
                or (ref and mr.normalize(code).strip().startswith(ref)) \
                or (r.then.ws_code or "").lower() == code
            if not in_scope:
                continue
        out.append({**d, "hits_7d": hits.get(r.rule_id, 0),
                    "updated_at": r.updated_at.isoformat() + "Z" if r.updated_at else None})
    return {"rules": out, "total": len(out), "actions": list(mr.ACTIONS),
            "watch_limits_7d": {k: v for k, v in hits.items() if k.startswith("watch:")}}


class RuleBody(BaseModel):
    rule: dict


@router.post("")
async def create_rule(body: RuleBody, admin: User = Depends(get_current_admin_user)) -> Any:
    fields, errors = parse_rule(body.rule, await _catalog_codes())
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    if await MatchingRule.find_one(MatchingRule.rule_id == fields["rule_id"]):
        raise HTTPException(status_code=409, detail=f"A rule with id {fields['rule_id']} exists")
    rule = MatchingRule(**fields)
    await rule.insert()
    return rule_to_dict(rule)


@router.put("/{rule_id}")
async def update_rule(rule_id: str, body: RuleBody, admin: User = Depends(get_current_admin_user)) -> Any:
    rule = await MatchingRule.find_one(MatchingRule.rule_id == rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    fields, errors = parse_rule({**body.rule, "id": rule_id}, await _catalog_codes())
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    for k, v in fields.items():
        setattr(rule, k, v)
    rule.updated_at = datetime.utcnow()
    await rule.save()
    return rule_to_dict(rule)


class ActiveBody(BaseModel):
    active: bool


@router.patch("/{rule_id}/active")
async def set_active(rule_id: str, body: ActiveBody, admin: User = Depends(get_current_admin_user)) -> Any:
    rule = await MatchingRule.find_one(MatchingRule.rule_id == rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    rule.active = body.active
    rule.updated_at = datetime.utcnow()
    await rule.save()
    return rule_to_dict(rule)


@router.delete("/{rule_id}")
async def delete_rule(rule_id: str, admin: User = Depends(get_current_admin_user)) -> Any:
    """Deleting is only possible here, by hand (a file can switch a rule off, not delete it)."""
    rule = await MatchingRule.find_one(MatchingRule.rule_id == rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    await rule.delete()
    return {"deleted": rule_id}


# ------------------------------------------------------- import / export ---- #

class ImportBody(BaseModel):
    content: str


async def _plan_import(content: str) -> dict:
    catalog = await _catalog_codes()
    existing = {r.rule_id: r for r in await MatchingRule.find_all().to_list()}
    lines = []
    seen: dict[str, int] = {}
    for n, raw in enumerate(content.splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            lines.append({"line": n, "status": "error", "errors": [f"Not valid JSON ({exc.msg})"]})
            continue
        fields, errors = parse_rule(data, catalog)
        rid = (data.get("id") if isinstance(data, dict) else None) or None
        if not errors and rid in seen:
            errors = [f"id {rid} is also on line {seen[rid]}"]
        if errors:
            lines.append({"line": n, "id": rid, "status": "error", "errors": errors})
            continue
        seen[fields["rule_id"]] = n
        old = existing.get(fields["rule_id"])
        status = "new" if old is None else ("unchanged" if _same(old, fields) else "updated")
        lines.append({"line": n, "id": fields["rule_id"], "status": status, "action": fields["then"].action,
                      "_fields": fields})
    counts = {s: sum(1 for l in lines if l["status"] == s) for s in ("new", "updated", "unchanged", "error")}
    return {"lines": lines, "counts": counts}


def _public(plan: dict) -> dict:
    return {"counts": plan["counts"],
            "lines": [{k: v for k, v in l.items() if k != "_fields"} for l in plan["lines"]]}


@router.post("/import/preview")
async def import_preview(body: ImportBody, admin: User = Depends(get_current_admin_user)) -> Any:
    """X new, Y updated, Z with errors (line number and reason); nothing is saved."""
    return _public(await _plan_import(body.content))


@router.post("/import/apply")
async def import_apply(body: ImportBody, admin: User = Depends(get_current_admin_user)) -> Any:
    """Saves the new and changed rules; lines with errors are skipped. Same file twice = no change."""
    plan = await _plan_import(body.content)
    now = datetime.utcnow()
    for l in plan["lines"]:
        if l["status"] == "new":
            await MatchingRule(**l["_fields"], created_at=now, updated_at=now).insert()
        elif l["status"] == "updated":
            rule = await MatchingRule.find_one(MatchingRule.rule_id == l["id"])
            for k, v in l["_fields"].items():
                setattr(rule, k, v)
            rule.updated_at = now
            await rule.save()
    return _public(plan)


@router.get("/export")
async def export_rules(admin: User = Depends(get_current_admin_user)) -> Response:
    rules = await MatchingRule.find_all().sort([("priority", 1), ("rule_id", 1)]).to_list()
    body = "".join(json.dumps(rule_to_dict(r), ensure_ascii=False) + "\n" for r in rules)
    stamp = datetime.utcnow().strftime("%Y-%m-%d")
    return Response(content=body, media_type="application/x-ndjson",
                    headers={"Content-Disposition": f'attachment; filename="matching-rules-{stamp}.jsonl"'})


# --------------------------------------------------------------- test box ---- #

class TestBody(BaseModel):
    text: str
    year: Optional[int] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    side: Optional[str] = "WTS"
    ws_code: Optional[str] = None  # what the AI picked, to test a rule against it


@router.post("/test")
async def test_line(body: TestBody, admin: User = Depends(get_current_admin_user)) -> Any:
    """Match a pasted line like the generator does (text matcher, then the rules)."""
    from app.services.wtb_wts_service import _match_listing_text, cached_watch_index

    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Paste a chat line")
    index = await cached_watch_index()
    matches, diag, _score, extracted = _match_listing_text(text, index, None)
    codes = [m.get("ws_code") for m in matches if m.get("ws_code")]
    text_match = codes[0] if len(codes) == 1 else None
    year = body.year
    price, currency = body.price, (body.currency or "").upper() or None
    if year is None:
        m = re.search(r"\b(?:19|20)\d{2}\b", text)
        year = int(m.group(0)) if m else None
    facts = mr.RowFacts(
        text=text,
        ws_code=(body.ws_code or text_match),
        candidates=codes if len(codes) > 1 else [],
        year=year,
        price=price,
        currency=currency,
        side=(body.side or "WTS").upper(),
    )
    rs = await mr.load_ruleset()
    decision = mr.evaluate(facts, rs)
    final = decision.ws_code if decision.action in ("assign", "keep") else None
    rule = None
    if decision.rule_id and not decision.rule_id.startswith("watch:"):
        r = await MatchingRule.find_one(MatchingRule.rule_id == decision.rule_id)
        rule = rule_to_dict(r) if r else None
    return {
        "text_match": text_match,
        "candidates": codes,
        "extracted_reference": extracted,
        "year": year,
        "price": price,
        "currency": currency,
        "result": {
            "action": decision.action,
            "ws_code": final,
            "rule_id": decision.rule_id,
            "reason": decision.reason or ("No rule applies: the matched watch stays" if decision.action == "keep" else ""),
        },
        "rule": rule,
    }


# ----------------------------------------------- impact on existing orders ---- #

def _order_facts(o: dict) -> mr.RowFacts:
    return mr.RowFacts(
        text=o.get("source_text") or "",
        ws_code=o.get("ws_code"),
        year=o.get("year"),
        price=o.get("price"),
        currency=o.get("currency"),
        side="WTB" if o.get("order_type") == "buy" else "WTS",
        group=o.get("source_group"),
        dealer=o.get("whatsapp_phone"),
        country=o.get("country_code"),
    )


async def _scope_query(rule, rs: mr.RuleSet) -> dict:
    q: dict = {"status": {"$in": [OrderStatus.ACTIVE.value, OrderStatus.HELD.value]},
               "source_text": {"$nin": [None, ""]}}
    codes = list(rule.scope.ws_code)
    if rule.scope.reference:
        ref = mr.normalize(rule.scope.reference).strip()
        codes += [w["ws_code"] for w in rs.watches.values()
                  if mr.normalize(w["ws_code"]).strip().startswith(ref)
                  or mr.normalize(w.get("reference")).strip().startswith(ref)]
    if codes and not (rule.scope.brand and rule.scope.brand != "*"):
        q["ws_code"] = {"$in": sorted(set(codes))}
    elif rule.scope.brand and rule.scope.brand != "*":
        q["brand"] = {"$regex": f"^{re.escape(rule.scope.brand)}$", "$options": "i"}
        if codes:
            q["ws_code"] = {"$in": sorted(set(codes))}
    # The words narrow the scan in the database (a rule for every brand would otherwise read
    # every order); the engine still decides each match.
    words = list(rule.when.text_any) or list(rule.when.text_all)[:1]
    patterns = [p for p in (mr.word_regex(w) for w in words) if p]
    if patterns:
        q["$and"] = [{"source_text": {"$regex": "|".join(f"(?:{p})" for p in patterns), "$options": "i"}}]
    return q


async def _impact(rule: MatchingRule) -> tuple[list[dict], int]:
    """Existing orders this rule alone would change: (changes, orders scanned)."""
    rs = await mr.load_ruleset()
    rs.rules = [rule]
    q = await _scope_query(rule, rs)
    fields = {"ws_code": 1, "source_text": 1, "year": 1, "price": 1, "currency": 1, "order_type": 1,
              "source_group": 1, "whatsapp_phone": 1, "country_code": 1, "status": 1, "brand": 1}
    docs = await Order.get_motor_collection().find(q, fields).limit(IMPACT_SCAN_LIMIT).to_list(length=None)
    changes = []
    for o in docs:
        d = mr.evaluate(_order_facts(o), rs)
        if d.rule_id != rule.rule_id or d.action == "keep":
            continue
        if d.action == "assign" and (d.ws_code or "").lower() == (o.get("ws_code") or "").lower():
            continue
        changes.append({
            "order_id": str(o["_id"]),
            "ws_code": o.get("ws_code"),
            "action": d.action,
            "new_ws_code": d.ws_code if d.action == "assign" else None,
            "reason": d.reason,
            "status": o.get("status"),
            "side": "WTB" if o.get("order_type") == "buy" else "WTS",
            "price": o.get("price"),
            "currency": o.get("currency"),
            "year": o.get("year"),
            "source_text": (o.get("source_text") or "")[:300],
        })
    return changes, len(docs)


class ImpactBody(BaseModel):
    rule: dict  # the rule as edited (saved or not)


@router.post("/impact")
async def impact_preview(body: ImpactBody, admin: User = Depends(get_current_admin_user)) -> Any:
    """"This rule would change X existing orders", with the list (first 200)."""
    fields, errors = parse_rule(body.rule, await _catalog_codes())
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    changes, scanned = await _impact(MatchingRule(**fields))
    return {"count": len(changes), "scanned": scanned, "orders": changes[:IMPACT_LIST_LIMIT]}


@router.post("/{rule_id}/apply")
async def impact_apply(rule_id: str, admin: User = Depends(get_current_admin_user)) -> Any:
    """Apply a saved rule to the existing orders. assign moves the order to the rule's watch;
    forbid / review / ignore put it on hold (out of the app). Nothing is deleted, and
    every change keeps the previous watch and status for /undo."""
    from app.models.watch import Watch

    rule = await MatchingRule.find_one(MatchingRule.rule_id == rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    changes, _ = await _impact(rule)
    coll = Order.get_motor_collection()
    now = datetime.utcnow()
    targets: dict[str, Optional[dict]] = {}
    moved = held = 0
    from bson import ObjectId

    for c in changes:
        prev = {"rule_id": rule_id, "at": now, "previous_ws_code": c["ws_code"], "previous_status": c["status"]}
        if c["action"] == "assign":
            code = c["new_ws_code"]
            if code not in targets:
                targets[code] = await Watch.get_motor_collection().find_one(
                    {"ws_code": code}, {"brand": 1, "model": 1, "reference": 1})
            w = targets[code] or {}
            update = {"ws_code": code, "match_rule_id": rule_id, "rule_applied": prev}
            for k in ("brand", "model", "reference"):
                if w.get(k):
                    update[k] = w[k]
            await coll.update_one({"_id": ObjectId(c["order_id"])}, {"$set": update})
            moved += 1
        else:
            await coll.update_one({"_id": ObjectId(c["order_id"])},
                                  {"$set": {"status": OrderStatus.HELD.value, "match_rule_id": rule_id,
                                            "rule_applied": prev}})
            held += 1
    if moved or held:
        await mr.record_hits({rule_id: moved + held})
    return {"changed": moved + held, "moved": moved, "held": held}


@router.post("/{rule_id}/undo")
async def impact_undo(rule_id: str, admin: User = Depends(get_current_admin_user)) -> Any:
    """Put back the watch and status of every order this rule changed through /apply."""
    from app.models.watch import Watch

    coll = Order.get_motor_collection()
    restored = 0
    watches: dict = {}
    async for o in coll.find({"rule_applied.rule_id": rule_id}, {"rule_applied": 1}):
        prev = o["rule_applied"]
        update: dict = {"status": prev.get("previous_status") or OrderStatus.ACTIVE.value,
                        "ws_code": prev.get("previous_ws_code")}
        code = prev.get("previous_ws_code")
        if code and code not in watches:
            watches[code] = await Watch.get_motor_collection().find_one(
                {"ws_code": code}, {"brand": 1, "model": 1, "reference": 1})
        for k in ("brand", "model", "reference"):
            if (watches.get(code) or {}).get(k):
                update[k] = watches[code][k]
        await coll.update_one({"_id": o["_id"]}, {"$set": update,
                                                  "$unset": {"rule_applied": "", "match_rule_id": ""}})
        restored += 1
    return {"restored": restored}
