"""Fill the market caches right after the API starts (Dec 2026: every deploy emptied the
in-process caches, and the first visitors waited 0.4-3 s for rankings and counts)."""
import asyncio
import logging
import time

logger = logging.getLogger(__name__)

WARM_BRANDS = 6
WARM_PAGES = 2  # first two pages of 40 cards of every Show option


async def warm_market_caches(start_delay: float = 2.0) -> dict:
    from app.api.v1.endpoints import market_browse as mb

    await asyncio.sleep(start_delay)  # after the app serves its first requests
    t0 = time.monotonic()
    done = failed = 0

    async def cards(**kw) -> None:
        nonlocal done, failed
        args = dict(brand=None, signal=None, direction=None, collection=None, model=None,
                    reference=None, limit=40, offset=0, current_user=None)
        args.update(kw)
        try:
            await mb.market_cards(**args)
            done += 1
        except Exception as exc:  # warm-up never fails startup
            failed += 1
            logger.warning("market warm-up %s failed: %s", kw, exc)

    tabs: list = []
    try:
        tabs = list(await mb.brand_tabs(current_user=None))
    except Exception as exc:
        logger.warning("market warm-up: brand tabs failed: %s", exc)
    for sig in mb.SIGNALS:
        for page in range(WARM_PAGES):
            await cards(signal=sig, offset=page * 40)
        if sig in ("above_retail", "below_retail"):
            await cards(signal=sig, direction="least")
    for brand in tabs[:WARM_BRANDS]:
        await cards(brand=brand)
    logger.info("market warm-up: %d grid(s) ready in %.1fs (%d failed)", done, time.monotonic() - t0, failed)
    return {"done": done, "failed": failed}
