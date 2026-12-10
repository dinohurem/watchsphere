"""Daily AI spend: recorded per UTC day, with a hard budget (AI_DAILY_BUDGET_USD).

Dec 2026: the ingestion worker spent $200-250 a day on OpenAI. Every call site reports the usage
the API returned to ``record()``; ``allowed()`` turns False once today's recorded spend reaches the
budget. This is deliberately NOT ai_credit: running into the budget never pauses the pipeline
(``pause_reason`` / ``ProcessingPaused`` do not look at it) — deterministic imports continue and
the AI steps fall back to what they do when the AI is unavailable.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

COLLECTION = "ai_spend_daily"
CACHE_SECONDS = 30          # 8 workers must not read Mongo on every batch
BUDGET_REASON = "Not reviewed by the AI: daily AI budget reached"
# The four AI steps; every call site reports under one of them (anything else is stored as "other").
STEPS = ("review", "verify", "match", "image")

# (day, total spend, review spend, read at monotonic time) — record() also adds to it, so within one
# process the check is exact and only other processes' spend is up to CACHE_SECONDS old.
_cache: Optional[tuple[str, float, float, float]] = None
_alerted_day: Optional[str] = None


def _today() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d")


def _collection():
    from app.models.watch import Watch

    return Watch.get_motor_collection().database[COLLECTION]


def reset() -> None:
    global _cache, _alerted_day
    _cache = None
    _alerted_day = None


def _get(usage: Any, name: str) -> int:
    value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
    return value if isinstance(value, (int, float)) else 0


def _tokens(usage: Any) -> tuple[int, int, int]:
    """(input incl. cached, cached input, output) from an OpenAI or an Anthropic usage object."""
    if usage is None:
        return 0, 0, 0
    if isinstance(usage, dict):
        details = usage.get("prompt_tokens_details")
    else:
        details = getattr(usage, "prompt_tokens_details", None)
    if _get(usage, "prompt_tokens") or _get(usage, "completion_tokens"):  # OpenAI: prompt includes cached
        return int(_get(usage, "prompt_tokens")), int(_get(details, "cached_tokens") if details else 0), \
            int(_get(usage, "completion_tokens"))
    cached = int(_get(usage, "cache_read_input_tokens"))  # Anthropic: input excludes cache reads
    return int(_get(usage, "input_tokens")) + cached + int(_get(usage, "cache_creation_input_tokens")), \
        cached, int(_get(usage, "output_tokens"))


def price_for(model: str) -> dict:
    """Per-million prices of the model; an unknown model costs as much as the most expensive known one."""
    prices = settings.AI_PRICES_PER_MTOK or {}
    if model in prices:
        return prices[model]
    if not prices:
        return {"in": 0.0, "out": 0.0}
    return max(prices.values(), key=lambda p: (p.get("out", 0), p.get("in", 0)))


def cost_usd(model: str, usage: Any) -> float:
    total_in, cached, out = _tokens(usage)
    price = price_for(model)
    fresh = max(total_in - cached, 0)
    return (fresh * price.get("in", 0) + cached * price.get("in", 0) * settings.AI_CACHED_INPUT_RATIO
            + out * price.get("out", 0)) / 1_000_000


def _key(name: Optional[str]) -> str:
    return (name or "unknown").replace(".", "_").replace("$", "_")


async def record(model: str, usage: Any, step: str = "other") -> None:
    """Add one call's tokens and dollars to today's document, in total and under its step and model.
    Never raises into the caller."""
    global _cache
    try:
        total_in, cached, out = _tokens(usage)
        cost = cost_usd(model, usage)
        step_key = step if step in STEPS else "other"
        day = _today()
        figures = {"calls": 1, "input_tokens": total_in, "cached_tokens": cached, "output_tokens": out,
                   "cost_usd": cost}
        inc = dict(figures)
        for group, name in (("by_model", _key(model)), ("by_step", step_key)):
            for field, value in figures.items():
                inc[f"{group}.{name}.{field}"] = value
        await _collection().update_one({"_id": day}, {"$inc": inc}, upsert=True)
        if _cache and _cache[0] == day:
            _cache = (day, _cache[1] + cost, _cache[2] + (cost if step_key == "review" else 0.0), _cache[3])
    except Exception as exc:
        logger.warning("ai_budget: could not record usage: %s", exc)


async def _spends(fresh: bool = False) -> tuple[float, float]:
    """(total, review) spend of today."""
    global _cache
    day = _today()
    if not fresh and _cache and _cache[0] == day and time.monotonic() - _cache[3] < CACHE_SECONDS:
        return _cache[1], _cache[2]
    doc = await _collection().find_one({"_id": day}, {"cost_usd": 1, "by_step.review.cost_usd": 1})
    doc = doc or {}
    spend = float(doc.get("cost_usd") or 0.0)
    review = float(((doc.get("by_step") or {}).get("review") or {}).get("cost_usd") or 0.0)
    _cache = (day, spend, review, time.monotonic())
    return spend, review


async def spend_today(fresh: bool = False) -> float:
    return (await _spends(fresh))[0]


def review_allowance(budget: float, now: Optional[datetime] = None) -> float:
    """What the review step may have spent by now: AI_REVIEW_BUDGET_SHARE of the budget, released
    evenly over the UTC day (plus one hour up front). The review is by far the most expensive step
    (gpt-6-sol) and always has rows waiting, so without this it used the whole budget by early
    morning and verification, matching and image analysis of every later import ran without AI."""
    share = min(max(float(settings.AI_REVIEW_BUDGET_SHARE), 0.0), 1.0)
    now = now or datetime.utcnow()
    hours = now.hour + now.minute / 60 + now.second / 3600
    return budget * share * min(1.0, (hours + 1) / 24)


async def spend_for(day: str) -> float:
    try:
        doc = await _collection().find_one({"_id": day}, {"cost_usd": 1})
        return float((doc or {}).get("cost_usd") or 0.0)
    except Exception as exc:
        logger.warning("ai_budget: could not read spend of %s: %s", day, exc)
        return 0.0


async def breakdown_for(day: str) -> dict:
    """{"by_step": {...}, "by_model": {...}} of one UTC day. Days recorded before the per-step figures
    existed have no by_step (and by_model with only calls and cost_usd); missing figures read as 0."""
    try:
        doc = await _collection().find_one({"_id": day}) or {}
    except Exception as exc:
        logger.warning("ai_budget: could not read the breakdown of %s: %s", day, exc)
        return {"by_step": {}, "by_model": {}}
    return {"by_step": doc.get("by_step") or {}, "by_model": doc.get("by_model") or {}}


def breakdown_line(by_step: dict) -> str:
    """'review $1.20 (30 calls), verify ...' sorted by cost; empty when nothing was recorded per step."""
    parts = sorted(((float(v.get("cost_usd") or 0), name, int(v.get("calls") or 0)) for name, v in by_step.items()),
                   reverse=True)
    return ", ".join(f"{name} ${cost:.2f} ({calls} calls)" for cost, name, calls in parts)


async def allowed(step: Optional[str] = None) -> bool:
    """False once today's recorded spend has reached the budget; for step "review" also once the
    review has used its paced share (``review_allowance``), so the cheaper steps keep the rest of
    the budget all day. Fails open: a Mongo error must not switch the AI off (the pipeline would be
    down anyway)."""
    budget = float(settings.AI_DAILY_BUDGET_USD or 0)
    if budget <= 0:
        return True
    try:
        spend, review = await _spends()
    except Exception as exc:
        logger.warning("ai_budget: could not read today's spend: %s", exc)
        return True
    if spend < budget:
        return step != "review" or review < review_allowance(budget)
    await _alert_once(spend, budget)
    return False


async def _alert_once(spend: float, budget: float) -> None:
    """One email to the admins the first time the budget is reached on a UTC day (claimed in Mongo,
    so the 8 workers send one between them)."""
    global _alerted_day
    day = _today()
    if _alerted_day == day:
        return
    _alerted_day = day
    logger.error("ai_budget: daily AI budget of $%.2f reached ($%.2f spent); the AI steps are off until 00:00 UTC",
                 budget, spend)
    try:
        claimed = await _collection().find_one_and_update(
            {"_id": day, "alerted": {"$ne": True}}, {"$set": {"alerted": True}})
        if not claimed:
            return
        from app.services import pipeline_alert

        await pipeline_alert._send(
            [f"Today's AI spend reached ${spend:.2f} of the ${budget:.2f} daily budget (UTC day {day}).",
             "Rows still waiting for the AI review go to the Unsure tab; AI verification, matching and "
             "image analysis are skipped until 00:00 UTC. Deterministic imports continue.",
             "Raise AI_DAILY_BUDGET_USD to allow more."],
            title="The WatchSphere daily AI budget is reached",
            subject="WatchSphere – daily AI budget reached",
        )
    except Exception as exc:
        logger.warning("ai_budget: budget alert failed: %s", exc)
