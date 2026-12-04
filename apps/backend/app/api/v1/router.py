from fastapi import APIRouter
from app.api.v1.endpoints import (
    auth, market, inventory, chat, profile, admin, news,
    chat_groups, billing, watchlist_admin, default_watchlist_admin,
    activity, whatsapp, ai_insights, upload, orders, assistant, ai_chat,
    listing_fields, filters, support, reviews, notifications, app_settings,
    watch_alerts, wtb_wts, whatsapp_bridge
)

from app.api.v1.endpoints import catalog_admin

from app.api.v1.endpoints import fx, pipeline, approval, price_check

from app.api.v1.endpoints import remarks_admin, parser_audit, matching_rules_admin

from app.api.v1.endpoints import market_browse

from app.api.v1.endpoints import checks, checks_admin

from app.api.v1.endpoints import orders_bulk_fix
from app.api.v1.endpoints import approval_bulk, approval_file, approval_prices

api_router = APIRouter()

# Include routers
api_router.include_router(auth.router, prefix="/auth", tags=["authentication"])
api_router.include_router(checks_admin.router, prefix="/admin/checks", tags=["checks-admin"])
api_router.include_router(admin.router, prefix="/admin", tags=["admin"])
api_router.include_router(checks.router, prefix="/checks", tags=["checks"])
# market_browse must come before market: market.py ends with a /{watch_id:path} catch-all.
api_router.include_router(market_browse.router, prefix="/market", tags=["market"])
api_router.include_router(market.router, prefix="/market", tags=["market"])
api_router.include_router(inventory.router, prefix="/inventory", tags=["inventory"])
api_router.include_router(chat.router, prefix="/chat", tags=["chat"])
api_router.include_router(profile.router, prefix="/profile", tags=["profile"])
api_router.include_router(news.router, prefix="/news", tags=["news"])
api_router.include_router(chat_groups.router, prefix="/chat-groups", tags=["chat-groups"])
api_router.include_router(billing.router, prefix="/billing", tags=["billing"])
api_router.include_router(watchlist_admin.router, prefix="/watchlist", tags=["watchlist-admin"])
api_router.include_router(default_watchlist_admin.router, prefix="/default-watchlist", tags=["default-watchlist-admin"])
api_router.include_router(activity.router, prefix="/activity", tags=["activity"])
api_router.include_router(whatsapp.router, prefix="/whatsapp", tags=["whatsapp"])
api_router.include_router(ai_insights.router, prefix="/insights", tags=["ai-insights"])
api_router.include_router(upload.router, prefix="/upload", tags=["upload"])
# Before orders.router: its /admin/{order_id} routes would read "bulk-fix" as an id.
api_router.include_router(orders_bulk_fix.router, prefix="/orders/admin/bulk-fix", tags=["orders-admin"])
api_router.include_router(orders.router, prefix="/orders", tags=["orders"])
api_router.include_router(assistant.router, tags=["assistant"])
api_router.include_router(ai_chat.router, tags=["ai-chat"])
api_router.include_router(listing_fields.router, prefix="/listing-fields", tags=["listing-fields"])
api_router.include_router(filters.router, prefix="/filters", tags=["filters"])
api_router.include_router(support.router, prefix="/support", tags=["support"])
api_router.include_router(reviews.router, prefix="/reviews", tags=["reviews"])
api_router.include_router(notifications.router, prefix="/notifications", tags=["notifications"])
api_router.include_router(app_settings.router, prefix="/settings", tags=["settings"])
api_router.include_router(watch_alerts.router, prefix="/watch-alerts", tags=["watch-alerts"])
api_router.include_router(wtb_wts.router, prefix="/wtb-wts", tags=["wtb-wts"])
api_router.include_router(whatsapp_bridge.router, prefix="/whatsapp-bridge", tags=["whatsapp-bridge"])
api_router.include_router(catalog_admin.router, prefix="/catalog-admin", tags=["catalog-admin"])

api_router.include_router(parser_audit.router, prefix="/admin/parser-audit", tags=["parser-audit"])
api_router.include_router(remarks_admin.router, prefix="/admin/remarks", tags=["remarks-admin"])
api_router.include_router(matching_rules_admin.router, prefix="/admin/matching-rules", tags=["matching-rules-admin"])
from app.api.v1.endpoints import condition_recalc
api_router.include_router(condition_recalc.router, prefix="/admin/wts-condition", tags=["condition-recalc"])

api_router.include_router(fx.router, prefix="/fx", tags=["fx"])
api_router.include_router(pipeline.router, prefix="/pipeline", tags=["pipeline"])
api_router.include_router(approval_bulk.router, prefix="/approval", tags=["approval"])
api_router.include_router(approval_file.router, prefix="/approval/file", tags=["approval"])
api_router.include_router(approval_prices.router, prefix="/approval", tags=["approval"])
api_router.include_router(approval.router, prefix="/approval", tags=["approval"])
api_router.include_router(price_check.router, prefix="/price-check", tags=["price-check"])


@api_router.get("/status")
async def api_status():
    """API status check"""
    return {"status": "API v1 is running"}
