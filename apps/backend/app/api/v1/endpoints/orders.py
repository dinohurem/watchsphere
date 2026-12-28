from typing import Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query, Header, BackgroundTasks
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, field_serializer
from datetime import datetime, timedelta, timezone
from beanie import PydanticObjectId
import asyncio
import csv
import io
import logging

from app.core.deps import get_current_active_user, get_current_admin_user
from app.models.user import User
from app.models.order import Order, OrderType, OrderCondition, OrderStatus
from app.models.watch import Watch, WatchStatus
from app.api.v1.endpoints.activity import log_activity
from app.models.activity_log import ActivityType, EntityType
from app.models.notification import Notification, NotificationType as NotifType
from app.services import price_flags
from app.services.email import email_service
from app.services.notifications import notify_buy_offer, send_notification_to_multiple
from app.services.broadcast import broadcast_service
from app.services.fx import to_usd as fx_to_usd

logger = logging.getLogger(__name__)


router = APIRouter()


# Response Models
class OrderResponse(BaseModel):
    id: str
    order_type: OrderType
    brand: str
    model: str
    reference: Optional[str] = None
    watch_id: Optional[str] = None
    # Optional: WTB (buy) orders are allowed without a published price.
    price: Optional[float] = None
    currency: Optional[str] = None
    condition: Optional[OrderCondition] = None
    country_code: Optional[str] = None
    country_name: Optional[str] = None
    user_id: str
    user_name: Optional[str] = None
    status: OrderStatus
    has_box: bool = False
    has_papers: bool = False
    firm_order: bool = False
    notes: Optional[str] = None
    remarks: Optional[str] = None
    cover_image: Optional[str] = None
    images: List[str] = []
    created_at: datetime
    updated_at: Optional[datetime] = None
    # For sell orders: highest buy order price for same reference
    best_bid: Optional[float] = None
    # Price change percentage from watch model
    price_change: Optional[float] = None


class OrderBookEntry(BaseModel):
    """Entry for order book display"""
    id: str
    date: str  # Formatted date MM.DD.YY
    condition: Optional[str] = None  # "Used" or "Unworn"; WTB: "Only Unworn" / "Can be Used" / None (not stated)
    # Optional: WTB rows can omit price (and then have no currency either).
    price: Optional[float] = None
    currency: Optional[str] = None
    country_code: str
    country_name: Optional[str] = None
    has_box: bool
    has_papers: bool
    user_id: str
    user_name: Optional[str] = None
    whatsapp_phone: Optional[str] = None
    remarks: Optional[str] = None
    created_at: Optional[datetime] = None
    # Redesign v3 detail page: raw fields for client-side formatting / highlighting
    ws_code: Optional[str] = None
    year: Optional[int] = None
    watch_month: Optional[int] = None
    year_raw: Optional[str] = None
    condition_raw: Optional[str] = None
    firm_order: bool = False
    usd_price: Optional[float] = None
    first_seen_at: Optional[datetime] = None
    # Expired offers are listed (with ?range=) but not in lowest ask / median.
    expired: bool = False

    @field_serializer("created_at", "first_seen_at")
    def _iso_utc(self, v: Optional[datetime]) -> Optional[str]:
        # Stored as naive UTC; emit an explicit "Z" so clients don't parse it as local time.
        if v is None:
            return None
        if v.tzinfo is not None:
            v = v.astimezone(timezone.utc).replace(tzinfo=None)
        return v.isoformat() + "Z"


class OrderBookResponse(BaseModel):
    """Complete order book for a watch reference"""
    reference: str
    brand: str
    model: str
    buy_orders: List[OrderBookEntry]
    sell_orders: List[OrderBookEntry]
    total_buy_count: int = 0
    total_sell_count: int = 0
    lowest_ask: Optional[float] = None
    highest_bid: Optional[float] = None
    spread: Optional[float] = None
    # The same three numbers in EUR. lowest_ask/highest_bid above are raw prices in
    # the offer's own currency (HKD, USD, ...); these are comparable and safe to
    # label with a euro sign.
    lowest_ask_eur: Optional[float] = None
    highest_bid_eur: Optional[float] = None
    spread_eur: Optional[float] = None
    # All-time active listing counts (redesign v3 §0.4) – same numbers as the cards
    wts_count_all_time: int = 0
    wtb_count_all_time: int = 0
    # The ?range= the rows cover (None: active offers only, the old behaviour).
    range: Optional[str] = None


# Watch details sub-model for order detail response
class WatchDetailsResponse(BaseModel):
    image_url: Optional[str] = None
    images: list[str] = []
    # Basic information
    year: Optional[int] = None
    size: Optional[str] = None
    movement: Optional[str] = None
    case_material: Optional[str] = None
    bracelet_material: Optional[str] = None
    case_size: Optional[str] = None
    gender: Optional[str] = None
    availability: Optional[str] = None
    # Caliber information
    movement_type: Optional[str] = None
    caliber: Optional[str] = None
    base_caliber: Optional[str] = None
    power_reserve: Optional[str] = None
    number_of_jewels: Optional[int] = None
    # Case information
    case_diameter: Optional[str] = None
    water_resistance: Optional[str] = None
    bezel_material: Optional[str] = None
    crystal: Optional[str] = None
    dial: Optional[str] = None
    dial_numerals: Optional[str] = None
    # Bracelet/strap information
    bracelet_color: Optional[str] = None
    clasp_type: Optional[str] = None
    clasp_material: Optional[str] = None
    clasp: Optional[str] = None  # Alias for clasp_type for backwards compatibility


# Request Models
class OrderCreate(BaseModel):
    order_type: OrderType
    brand: str
    model: str
    reference: str
    watch_id: Optional[str] = None
    price: float
    currency: str = "EUR"
    condition: OrderCondition = OrderCondition.UNWORN
    country_code: str = "US"
    country_name: Optional[str] = None
    has_box: bool = False
    has_papers: bool = False
    notes: Optional[str] = None
    # Images (for sell orders)
    images: list[str] = []
    # Extended watch details (for sell listings)
    # Year is required for all orders (buy and sell)
    year: int  # Required field
    size: Optional[str] = None
    movement: Optional[str] = None
    case_material: Optional[str] = None
    bracelet_material: Optional[str] = None
    availability: Optional[str] = None
    gender: Optional[str] = None
    # Caliber information
    movement_type: Optional[str] = None
    caliber: Optional[str] = None
    base_caliber: Optional[str] = None
    power_reserve: Optional[str] = None
    number_of_jewels: Optional[int] = None
    # Case information
    case_diameter: Optional[str] = None
    water_resistance: Optional[str] = None
    bezel_material: Optional[str] = None
    crystal: Optional[str] = None
    dial: Optional[str] = None
    dial_numerals: Optional[str] = None
    # Bracelet/strap information
    bracelet_color: Optional[str] = None
    clasp_type: Optional[str] = None
    clasp_material: Optional[str] = None


class OrderUpdate(BaseModel):
    order_type: Optional[OrderType] = None
    brand: Optional[str] = None
    model: Optional[str] = None
    reference: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    condition: Optional[OrderCondition] = None
    country_code: Optional[str] = None
    country_name: Optional[str] = None
    has_box: Optional[bool] = None
    has_papers: Optional[bool] = None
    notes: Optional[str] = None
    user_name: Optional[str] = None
    whatsapp_phone: Optional[str] = None
    status: Optional[OrderStatus] = None
    created_at: Optional[datetime] = None
    # Catalog fields
    collection: Optional[str] = None
    oem_references: Optional[List[str]] = None
    dial: Optional[str] = None
    bracelet: Optional[str] = None
    ws_code: Optional[str] = None
    aliases: Optional[List[str]] = None
    description: Optional[str] = None
    # Extended watch details (for sell listings)
    images: Optional[list[str]] = None
    year: Optional[int] = None
    size: Optional[str] = None
    movement: Optional[str] = None
    case_material: Optional[str] = None
    bracelet_material: Optional[str] = None
    availability: Optional[str] = None
    gender: Optional[str] = None
    # Caliber information
    movement_type: Optional[str] = None
    caliber: Optional[str] = None
    base_caliber: Optional[str] = None
    power_reserve: Optional[str] = None
    number_of_jewels: Optional[int] = None
    # Case information
    case_diameter: Optional[str] = None
    water_resistance: Optional[str] = None
    bezel_material: Optional[str] = None
    crystal: Optional[str] = None
    dial: Optional[str] = None
    dial_numerals: Optional[str] = None
    # Bracelet/strap information
    bracelet_color: Optional[str] = None
    clasp_type: Optional[str] = None
    clasp_material: Optional[str] = None


# ============== PUBLIC ENDPOINTS ==============

class PriceHistoryPoint(BaseModel):
    """A single data point for price chart"""
    date: str  # ISO format date string
    price: float


class PriceHistoryResponse(BaseModel):
    """Price history from real sell orders, all in ``currency``"""
    reference: str
    points: List[PriceHistoryPoint]
    current_price: float
    price_change: float
    currency: str = "USD"


@router.get("/price-history/{reference:path}", response_model=PriceHistoryResponse)
async def get_price_history(
    reference: str,
    days: int = Query(default=365, le=730),
    currency: str = Query(default="USD", min_length=3, max_length=3),
) -> Any:
    """
    Get real price history from sell orders for chart display.

    Returns the lowest sell order price per day for the given ws_code (or reference),
    covering up to the requested number of days, converted to ``currency`` with the
    central FX table first: comparing raw prices put a 268,000 USD offer below
    2.1m HKD ones. Offers in a currency without a rate are left out. Includes both
    active and completed orders to show historical pricing.
    """
    import re as re_mod

    from app.services import fx

    cur = currency.upper()
    rates = await fx.load_rates()

    # Try ws_code-first lookup: a reference can cover several WS codes (dials).
    ws_regex = re_mod.compile(f"^{re_mod.escape(reference)}$", re_mod.IGNORECASE)
    watch_match = await Watch.find_one({"ws_code": {"$regex": ws_regex}})
    if watch_match and watch_match.ws_code:
        scope: dict = {"ws_code": watch_match.ws_code}
    else:
        scope = {"reference": reference}

    def converted(order) -> Optional[float]:
        if not order.price:
            return None
        return fx.convert(order.price, order.currency or "USD", cur, rates)

    cutoff_date = datetime.utcnow() - timedelta(days=days)
    sell_orders = await Order.find(
        scope, Order.order_type == OrderType.SELL, Order.created_at >= cutoff_date,
    ).to_list()

    # Group by date (day), take the lowest converted price per day
    daily_prices: dict[str, float] = {}
    for order in sell_orders:
        value = converted(order)
        if value is None:
            continue
        day_key = order.created_at.strftime("%Y-%m-%d")
        if day_key not in daily_prices or value < daily_prices[day_key]:
            daily_prices[day_key] = round(value, 2)

    points = [
        PriceHistoryPoint(date=day, price=price)
        for day, price in sorted(daily_prices.items())
    ]

    # Current price: lowest active sell (converted), or the last recorded point
    active = await Order.find(scope, Order.order_type == OrderType.SELL,
                              Order.status == OrderStatus.ACTIVE).to_list()
    active_values = [v for v in (converted(o) for o in active) if v is not None]
    current_price = round(min(active_values), 2) if active_values else (points[-1].price if points else 0.0)

    # Admin price (in the watch's own currency) for the price_change calculation
    watch = watch_match or await Watch.find_one(Watch.reference == reference, Watch.status == WatchStatus.ACTIVE)
    admin_price = fx.convert(watch.price, watch.currency or "EUR", cur, rates) if watch and watch.price else None

    price_change = 0.0
    if admin_price and admin_price > 0 and current_price > 0:
        price_change = ((current_price - admin_price) / admin_price) * 100

    return PriceHistoryResponse(
        reference=reference,
        points=points,
        current_price=current_price,
        price_change=price_change,
        currency=cur,
    )


def _first_priced_usd(orders) -> Optional[float]:
    """USD price of the first order in the (already price-sorted) list that has one."""
    for o in orders:
        if o.usd_price:
            return o.usd_price
    return None


async def _summary_in_eur(sell_orders, buy_orders):
    """Best ask, best bid and spread in EUR, from the stored USD prices."""
    from app.services import fx

    try:
        rates = await fx.load_rates()
    except Exception as e:
        logger.warning("order book summary: FX rates unavailable: %s", e)
        return None, None, None
    ask = fx.convert(_first_priced_usd(sell_orders), "USD", "EUR", rates)
    bid = fx.convert(_first_priced_usd(buy_orders), "USD", "EUR", rates)
    ask = round(ask) if ask else None
    bid = round(bid) if bid else None
    return ask, bid, (ask - bid if ask and bid else None)


def _book_entry(order: Order, user_names_map: dict, user_whatsapp_map: dict) -> OrderBookEntry:
    """One order book row as the apps show it."""
    import re as re_mod

    # Use order.user_name if available, otherwise lookup from user_names_map
    user_name = order.user_name or user_names_map.get(order.user_id)
    # Prefer order-level whatsapp_phone (set by admin), fall back to user profile
    whatsapp_phone = order.whatsapp_phone or user_whatsapp_map.get(order.user_id)

    # If year_raw is set (e.g., "2022+"), use it directly as date string.
    # When no warranty date was extracted from the dealer message, return empty
    # — don't fall back to the message timestamp (that was the "04/26 every row"
    # bug where dateless listings displayed the export month).
    year_raw = getattr(order, 'year_raw', None)
    if year_raw:
        # A year range goes out with an en dash: app builds up to 48 pass "2019-2021" to
        # new Date() and showed it as "05/87" (Dec 2026).
        date_str = re_mod.sub(r"^(\d{4})\s*[-/]\s*(\d{4})", r"\1–\2", year_raw)
    elif order.year:
        short_year = order.year % 100
        if order.watch_month:
            date_str = f"{order.watch_month:02d}.01.{short_year:02d}"
        else:
            # Bare year (no month) — emit just the 4-digit year so the
            # frontend renders "2022" instead of fabricating "01/22".
            date_str = f"{order.year}"
    else:
        date_str = ""

    # Use condition_raw if available (e.g., "Unworn only"), otherwise use enum value
    condition_raw = getattr(order, 'condition_raw', None)
    condition_str = condition_raw if condition_raw else (order.condition.value if order.condition else None)

    # Enforce WTB display vocabulary: WTB orders may ONLY show
    # "Only Unworn" or "Can be Used". Map any leaked WTS labels
    # (legacy rows, raw text without normalization) to the WTB pair.
    if order.order_type == OrderType.BUY:
        cond_lower = (condition_str or "").lower()
        if "unworn" in cond_lower or "new" in cond_lower or "bnib" in cond_lower:
            condition_str = "Only Unworn"
        elif cond_lower:
            condition_str = "Can be Used"

    remarks = getattr(order, 'remarks', None)

    return OrderBookEntry(
        id=str(order.id),
        date=date_str,
        condition=condition_str,
        price=order.price,
        currency=order.currency,
        country_code=order.country_code,
        country_name=order.country_name,
        has_box=order.has_box,
        has_papers=order.has_papers,
        user_id=order.user_id,
        user_name=user_name,
        whatsapp_phone=whatsapp_phone,
        remarks=remarks,
        created_at=order.created_at,
        ws_code=order.ws_code,
        year=order.year,
        watch_month=order.watch_month,
        year_raw=year_raw,
        condition_raw=condition_raw,
        firm_order=bool(getattr(order, 'firm_order', False)),
        usd_price=order.usd_price,
        first_seen_at=order.first_seen_at,
        expired=order.status == OrderStatus.EXPIRED,
    )


# "1W" stays accepted for app builds that still send it; 10D is the default.
BOOK_RANGE_DAYS = {"10D": 10, "1W": 7, "1M": 30, "3M": 90, "1Y": 365, "ALL": None}

BOOK_DEFAULT_RANGE = "10D"


@router.get("/book/{reference:path}", response_model=OrderBookResponse)
async def get_order_book(
    reference: str,
    limit: int = Query(default=20, le=5000),
    skip: int = Query(default=0, ge=0),
    range: Optional[str] = Query(default=None, description="10D | 1M | 3M | 1Y | ALL (1W kept for older apps); default 10D"),
) -> Any:
    """
    Get order book for a specific watch reference or ws_code.
    Returns both buy and sell orders sorted by price.

    Also lists the expired offers posted inside ``range`` (default 10D; ``ACTIVE`` = none), marked ``expired``:
    expired does not mean hidden. Lowest
    ask, highest bid and spread always come from active offers only.
    """
    import re as re_mod

    # Strict ws_code-only lookup (case-insensitive). No reference fallback —
    # orders must match by full ws_code to prevent mixing up watch variants.
    ws_regex = re_mod.compile(f"^{re_mod.escape(reference)}$", re_mod.IGNORECASE)
    watch = await Watch.find_one({"ws_code": {"$regex": ws_regex}})

    # Sort by usd_price if available, fall back to price
    # usd_price allows correct cross-currency sorting
    # Active offers first ("active" < "expired"), the expired ones of the period below them.
    buy_sort = [("status", 1), ("usd_price", -1), ("price", -1)]
    sell_sort = [("status", 1), ("usd_price", 1), ("price", 1)]

    # No Watch found by ws_code: match the given code only. Do NOT fall back to
    # reference matching (would collapse distinct variants together).
    ws_code = watch.ws_code if watch and watch.ws_code else reference
    rng = (range or "").upper() or BOOK_DEFAULT_RANGE
    # ACTIVE: no expired offers, for screens that do not render the expired state.
    if rng and rng != "ACTIVE" and rng not in BOOK_RANGE_DAYS:
        raise HTTPException(status_code=422, detail=f"range must be one of {', '.join(BOOK_RANGE_DAYS)}, ACTIVE")
    status_filter: dict = {"status": OrderStatus.ACTIVE.value}
    if rng == "ACTIVE":
        rng = None
    if rng:
        # A superseded offer is an older copy of a live offer (duplicate clean-up), not history.
        expired: dict = {"status": OrderStatus.EXPIRED.value, "superseded_by": None}
        days = BOOK_RANGE_DAYS[rng]
        if days is not None:
            expired["created_at"] = {"$gte": datetime.utcnow() - timedelta(days=days)}
        status_filter = {"$or": [{"status": OrderStatus.ACTIVE.value}, expired]}
    buy_query = Order.find({"ws_code": ws_code, "order_type": OrderType.BUY.value, **status_filter})
    sell_query = Order.find({"ws_code": ws_code, "order_type": OrderType.SELL.value, **status_filter})

    total_buy_count = await buy_query.count()
    total_sell_count = await sell_query.count()
    buy_orders = await buy_query.sort(buy_sort).skip(skip).limit(limit).to_list()
    sell_orders = await sell_query.sort(sell_sort).skip(skip).limit(limit).to_list()
    brand = watch.brand if watch else ""
    model = watch.model if watch else ""

    # Collect all user IDs that need name lookup
    all_orders = buy_orders + sell_orders
    user_ids_needing_names = [o.user_id for o in all_orders if not o.user_name]

    # Fetch user names and whatsapp phones in batch
    user_names_map = {}
    user_whatsapp_map = {}
    if user_ids_needing_names:
        users = await User.find(
            {"_id": {"$in": [PydanticObjectId(uid) for uid in user_ids_needing_names]}}
        ).to_list()
        user_names_map = {str(u.id): u.name for u in users}
        user_whatsapp_map = {str(u.id): u.whatsapp_phone for u in users if u.whatsapp_phone}

    def format_order(order: Order) -> OrderBookEntry:
        return _book_entry(order, user_names_map, user_whatsapp_map)

    formatted_buy = [format_order(o) for o in buy_orders]
    formatted_sell = [format_order(o) for o in sell_orders]

    # Calculate spread: active offers only (the page may be a later one, or hold
    # expired rows with ?range=).
    best_sell = await Order.find({"ws_code": ws_code, "order_type": OrderType.SELL.value,
                                  "status": OrderStatus.ACTIVE.value}).sort(sell_sort).limit(10).to_list()
    best_buy = await Order.find({"ws_code": ws_code, "order_type": OrderType.BUY.value,
                                 "status": OrderStatus.ACTIVE.value}).sort(buy_sort).limit(10).to_list()
    lowest_ask = best_sell[0].price if best_sell else None
    highest_bid = best_buy[0].price if best_buy else None
    spread = None
    if lowest_ask and highest_bid:
        spread = lowest_ask - highest_bid
    lowest_ask_eur, highest_bid_eur, spread_eur = await _summary_in_eur(best_sell, best_buy)

    wts_all_time, wtb_all_time = total_sell_count, total_buy_count
    if watch and watch.ws_code:
        try:
            from app.services.market_cards import stats_for

            st = (await stats_for([watch.ws_code])).get(watch.ws_code) or {}
            wts_all_time = int(st.get("wts_count", wts_all_time) or 0)
            wtb_all_time = int(st.get("wtb_count", wtb_all_time) or 0)
        except Exception as e:
            logger.warning("order book all-time counts fell back to totals: %s", e)

    return OrderBookResponse(
        reference=reference,
        brand=brand,
        model=model,
        buy_orders=formatted_buy,
        sell_orders=formatted_sell,
        total_buy_count=total_buy_count,
        total_sell_count=total_sell_count,
        lowest_ask=lowest_ask,
        highest_bid=highest_bid,
        spread=spread,
        lowest_ask_eur=lowest_ask_eur,
        highest_bid_eur=highest_bid_eur,
        spread_eur=spread_eur,
        wts_count_all_time=wts_all_time,
        wtb_count_all_time=wtb_all_time,
        range=rng,
    )


# ---- Paged order book (watch detail table) ---------------------------------------------------
#
# The detail screens used to download every listing of a watch (limit=5000, often 500+ rows,
# ~300 KB) and filter, sort and page them on the phone. /book-page does the same work on the
# server and returns one page of 30 rows, so a watch opens with only the rows it shows.

BOOK_PAGE_SIZE = 30
BOOK_PAGE_MAX = 100
# A push / Activity link may point at a row far down the list (a 126500LN offer was row 802 of
# 955): the first page then runs to it, so the marked row is always on screen. The cap only
# guards against a runaway book.
BOOK_HIGHLIGHT_MAX = 5000
EU_COUNTRY_CODES = {
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT",
    "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "CH", "GB", "NO",
}
_BOOK_PAGE_FIELDS = {
    "_id": 1, "status": 1, "price": 1, "currency": 1, "usd_price": 1, "created_at": 1,
    "country_code": 1, "year": 1, "watch_month": 1, "year_raw": 1,
}


class OrderBookPage(BaseModel):
    """One page of one side of a watch's order book."""
    reference: str
    side: str
    items: List[OrderBookEntry]
    offset: int
    limit: int
    # Rows after every filter: the length of the whole scrollable list.
    total: int
    has_more: bool
    # Rows on this side in the range before the location / year / period filters, so the app
    # can tell "nothing in this period" from "no listings yet".
    side_total: int
    # Position of the first highlighted row in the list (None when absent).
    highlight_index: Optional[int] = None
    # Side that holds a highlighted row (first page only), for links opened without a side.
    highlight_side: Optional[str] = None
    # First page only: the numbers around the table.
    summary: Optional[dict] = None


def _csv(value: Optional[str]) -> list[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def _csv_ints(value: Optional[str], name: str) -> list[int]:
    try:
        return [int(p) for p in _csv(value)]
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{name} must be comma-separated numbers")


def book_row_month_year(row: dict) -> tuple[Optional[int], Optional[int]]:
    """(month, year) of a row's watch date, as the table shows it.

    "2022" / "2022+" carry a year only and a range ("2019-2021") neither, like the apps'
    Year filter always did."""
    import re as re_mod

    raw = (row.get("year_raw") or "").strip()
    if raw:
        bare = re_mod.match(r"^(\d{4})\+?$", raw)
        if bare:
            return None, int(bare.group(1))
        if re_mod.match(r"^\d{4}\s*[-–/]\s*\d{4}", raw):
            return None, None
    year = row.get("year")
    if not year:
        return None, None
    return (row.get("watch_month") or None), int(year)


def arrange_book_rows(
    rows: list[dict],
    *,
    rates: dict,
    sort: str,
    days: Optional[int],
    locations: list[str],
    years: list[int],
    months: list[int],
    highlight: set[str],
    now: Optional[datetime] = None,
) -> list[dict]:
    """Filter and order the rows exactly as the detail table did on the phone."""
    from app.services import fx

    now = now or datetime.utcnow()
    wanted = {loc.upper() for loc in locations}
    out = []
    for row in rows:
        rid = str(row["_id"])
        if wanted:
            code = (row.get("country_code") or "us").upper()
            if not (code in wanted or ("EU" in wanted and code in EU_COUNTRY_CODES)):
                continue
        if years or months:
            month, year = book_row_month_year(row)
            if years and (year is None or year not in years):
                continue
            if months and (month is None or month not in months):
                continue
        created = row.get("created_at")
        if days is not None and rid not in highlight and created is not None:
            if now - created > timedelta(days=days):
                continue
        out.append(row)

    def usd(row: dict) -> Optional[float]:
        price = row.get("price")
        if price is None:
            return None
        value = fx.convert(price, row.get("currency") or "EUR", "USD", rates)
        return value if value is not None else row.get("usd_price")

    def expired(row: dict) -> int:
        return int(row.get("status") == OrderStatus.EXPIRED.value)

    # The id breaks ties (same price, same import time), so pages never overlap or skip a row.
    if sort == "newest":
        out.sort(key=lambda r: (expired(r), -(r["created_at"].timestamp() if r.get("created_at") else 0),
                                str(r["_id"])))
    else:
        out.sort(key=lambda r: (expired(r), (p := usd(r)) is None, p or 0, str(r["_id"])))
    return out


async def _book_summary(ws_code: str, watch: Optional[Watch]) -> dict:
    """Lowest ask / highest bid (active offers only), all-time counts and the countries."""
    sell_sort = [("usd_price", 1), ("price", 1)]
    buy_sort = [("usd_price", -1), ("price", -1)]
    active = {"ws_code": ws_code, "status": OrderStatus.ACTIVE.value}
    sell_q = {**active, "order_type": OrderType.SELL.value}
    buy_q = {**active, "order_type": OrderType.BUY.value}

    async def all_time() -> Optional[dict]:
        if not (watch and watch.ws_code):
            return None
        try:
            from app.services.market_cards import stats_for

            return (await stats_for([watch.ws_code])).get(watch.ws_code) or {}
        except Exception as e:
            logger.warning("order book page: all-time counts fell back to totals: %s", e)
            return None

    # Independent queries, run at the same time (one after another they took 225-310 ms).
    best_sell, best_buy, wts, wtb, st, countries = await asyncio.gather(
        Order.find(sell_q).sort(sell_sort).limit(10).to_list(),
        Order.find(buy_q).sort(buy_sort).limit(10).to_list(),
        Order.find(sell_q).count(),
        Order.find(buy_q).count(),
        all_time(),
        Order.get_motor_collection().aggregate([
            {"$match": {"ws_code": ws_code, "status": {"$in": [OrderStatus.ACTIVE.value, OrderStatus.EXPIRED.value]}}},
            {"$group": {"_id": {"$toUpper": {"$ifNull": ["$country_code", "US"]}},
                        "name": {"$first": "$country_name"}}},
        ]).to_list(length=None),
    )
    lowest_ask_eur, highest_bid_eur, spread_eur = await _summary_in_eur(best_sell, best_buy)
    if st is not None:
        wts = int(st.get("wts_count", wts) or 0)
        wtb = int(st.get("wtb_count", wtb) or 0)
    return {
        "brand": watch.brand if watch else "",
        "model": watch.model if watch else "",
        "lowest_ask": best_sell[0].price if best_sell else None,
        "lowest_ask_currency": best_sell[0].currency if best_sell else None,
        "highest_bid": best_buy[0].price if best_buy else None,
        "highest_bid_currency": best_buy[0].currency if best_buy else None,
        "lowest_ask_eur": lowest_ask_eur,
        "highest_bid_eur": highest_bid_eur,
        "spread_eur": spread_eur,
        "wts_count_all_time": wts,
        "wtb_count_all_time": wtb,
        "countries": sorted(
            ({"code": c["_id"], "name": c.get("name") or c["_id"]} for c in countries if c["_id"]),
            key=lambda c: c["name"],
        ),
    }


# The summary is the same for both sides and every page: the app asks for WTS and WTB at once,
# and the web prefetches the other side. Kept briefly and shared by requests in flight.
BOOK_SUMMARY_TTL_SECONDS = 45
_summary_cache: dict[str, tuple[float, dict]] = {}
_summary_inflight: dict[str, asyncio.Task] = {}


def clear_book_summary_cache() -> None:
    _summary_cache.clear()
    _summary_inflight.clear()


async def _cached_book_summary(ws_code: str, watch: Optional[Watch]) -> dict:
    import time

    hit = _summary_cache.get(ws_code)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    task = _summary_inflight.get(ws_code)
    if task is None or task.done():
        task = asyncio.ensure_future(_book_summary(ws_code, watch))
        _summary_inflight[ws_code] = task
    try:
        summary = await asyncio.shield(task)
    finally:
        if task.done():
            _summary_inflight.pop(ws_code, None)
    _summary_cache[ws_code] = (time.monotonic() + BOOK_SUMMARY_TTL_SECONDS, summary)
    if len(_summary_cache) > 2000:  # bounded: drop the oldest half
        for k in sorted(_summary_cache, key=lambda k: _summary_cache[k][0])[:1000]:
            _summary_cache.pop(k, None)
    return summary


async def _find_book_watch(code: str) -> Optional[Watch]:
    """The catalogue watch for a ws_code: exact (indexed) first, then case-insensitive."""
    import re as re_mod

    watch = await Watch.find_one({"ws_code": code})
    if watch:
        return watch
    return await Watch.find_one({"ws_code": {"$regex": f"^{re_mod.escape(code)}$", "$options": "i"}})


@router.get("/book-page/{reference:path}", response_model=OrderBookPage)
async def get_order_book_page(
    reference: str,
    side: str = Query(..., description="wts (sell offers) | wtb (buy requests)"),
    range: Optional[str] = Query(default=None, description="10D | 1M | 3M | 1Y | ALL; default 10D"),
    sort: str = Query(default="cheapest", description="cheapest | newest"),
    locations: Optional[str] = Query(default=None, description="Country codes, comma-separated; EU = all of Europe"),
    years: Optional[str] = Query(default=None, description="Watch years, comma-separated"),
    months: Optional[str] = Query(default=None, description="Watch months 1-12, comma-separated"),
    highlight: Optional[str] = Query(default=None, description="Order ids to keep visible, comma-separated"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=BOOK_PAGE_SIZE, ge=1, le=BOOK_PAGE_MAX),
    context: int = Query(default=0, ge=0, le=BOOK_PAGE_MAX,
                         description="With highlight: start this many rows above the highlighted one "
                                     "instead of at row 0 (the app loads the rows above on demand)"),
) -> Any:
    """One page of a watch's WTS or WTB table, filtered and sorted on the server.

    Same rows and order as the full book the apps filtered themselves: active offers first,
    expired offers of the period below them; ``cheapest`` compares prices across currencies.
    Offset 0 also returns ``summary`` (best prices, counts, countries)."""
    from app.services import fx

    side = side.lower()
    if side not in ("wts", "wtb"):
        raise HTTPException(status_code=422, detail="side must be 'wts' or 'wtb'")
    sort = sort.lower()
    if sort not in ("cheapest", "newest"):
        raise HTTPException(status_code=422, detail="sort must be 'cheapest' or 'newest'")
    rng = (range or "").upper() or BOOK_DEFAULT_RANGE
    if rng not in BOOK_RANGE_DAYS:
        raise HTTPException(status_code=422, detail=f"range must be one of {', '.join(BOOK_RANGE_DAYS)}")
    days = BOOK_RANGE_DAYS[rng]
    year_list = _csv_ints(years, "years")
    month_list = _csv_ints(months, "months")
    highlight_ids = set(_csv(highlight))

    watch = await _find_book_watch(reference)
    ws_code = watch.ws_code if watch and watch.ws_code else reference
    order_type = OrderType.SELL.value if side == "wts" else OrderType.BUY.value
    # The numbers around the table load while the rows are read.
    summary_task = asyncio.ensure_future(_cached_book_summary(ws_code, watch)) \
        if offset == 0 or (context and highlight_ids) else None

    expired: dict = {"status": OrderStatus.EXPIRED.value, "superseded_by": None}
    if days is not None:
        expired["created_at"] = {"$gte": datetime.utcnow() - timedelta(days=days)}
    query = {"ws_code": ws_code, "order_type": order_type,
             "$or": [{"status": OrderStatus.ACTIVE.value}, expired]}
    rows = await Order.get_motor_collection().find(query, _BOOK_PAGE_FIELDS).to_list(length=None)

    rates = await fx.load_rates()
    arranged = arrange_book_rows(
        rows, rates=rates, sort=sort, days=days, locations=_csv(locations),
        years=year_list, months=month_list, highlight=highlight_ids,
    )
    highlight_index = next(
        (i for i, r in enumerate(arranged) if str(r["_id"]) in highlight_ids), None)
    page_limit = limit
    if offset == 0 and highlight_index is not None:
        if context:
            # A window around the marked row: a few rows above it and a page below.
            offset = max(0, highlight_index - context)
            page_limit = highlight_index - offset + limit
        else:
            page_limit = min(max(limit, highlight_index + limit), BOOK_HIGHLIGHT_MAX)
    page_ids = [r["_id"] for r in arranged[offset:offset + page_limit]]

    docs = {o.id: o for o in await Order.find({"_id": {"$in": page_ids}}).to_list()}
    page = [docs[i] for i in page_ids if i in docs]
    need_names = [o.user_id for o in page if not o.user_name and o.user_id]
    names: dict = {}
    phones: dict = {}
    if need_names:
        valid = [PydanticObjectId(u) for u in set(need_names) if PydanticObjectId.is_valid(u)]
        for u in await User.find({"_id": {"$in": valid}}).to_list():
            names[str(u.id)] = u.name
            if u.whatsapp_phone:
                phones[str(u.id)] = u.whatsapp_phone

    highlight_side = None
    summary = None
    if summary_task is not None:
        if highlight_ids:
            valid_ids = [PydanticObjectId(h) for h in highlight_ids if PydanticObjectId.is_valid(h)]
            marked = await Order.get_motor_collection().find_one(
                {"_id": {"$in": valid_ids}}, {"order_type": 1})
            if marked:
                highlight_side = "wtb" if marked.get("order_type") == OrderType.BUY.value else "wts"
        summary = await summary_task

    end = offset + len(page_ids)
    return OrderBookPage(
        reference=reference,
        side=side,
        items=[_book_entry(o, names, phones) for o in page],
        offset=offset,
        limit=page_limit,
        total=len(arranged),
        has_more=end < len(arranged),
        side_total=len(rows),
        highlight_index=highlight_index,
        highlight_side=highlight_side,
        summary=summary,
    )


# ============== USER ENDPOINTS ==============

async def notify_sellers_of_buy_order(
    order: Order,
    buyer: User,
):
    """
    Background task to notify sellers when a buy order is placed.
    Finds all active sell orders for the same reference and notifies those sellers.
    """
    try:
        logger.info(f"notify_sellers_of_buy_order called for order {order.id}, reference: {order.reference}, buyer: {buyer.id}")

        # Find all active sell orders for the same reference (excluding buyer's own)
        sell_orders = await Order.find(
            Order.reference == order.reference,
            Order.order_type == OrderType.SELL,
            Order.status == OrderStatus.ACTIVE,
            Order.user_id != str(buyer.id),
        ).to_list()

        logger.info(f"Query conditions: reference={order.reference}, type=SELL, status=ACTIVE, user_id!={buyer.id}")
        logger.info(f"Found {len(sell_orders)} matching sell orders")

        if not sell_orders:
            logger.info(f"No active sell orders found for reference {order.reference}")
            return

        # Get unique seller IDs
        seller_ids = list(set([o.user_id for o in sell_orders]))
        logger.info(f"Found {len(seller_ids)} sellers to notify for buy order on {order.reference}")

        # Fetch all sellers
        sellers = await User.find(
            {"_id": {"$in": [PydanticObjectId(sid) for sid in seller_ids]}}
        ).to_list()

        for seller in sellers:
            # Check if user has notifications enabled for buy offers
            if not seller.notifications_enabled or not seller.notify_buy_offers:
                logger.info(f"Skipping notification for seller {seller.id} - notifications disabled")
                continue

            # Create notification in database
            notification = Notification(
                user_id=str(seller.id),
                type=NotifType.NEW_OFFER,
                title="New offer",
                body=f"{buyer.name} placed a buy order for {order.reference} at {order.currency} {order.price:,.0f}",
                reference=order.reference,
                order_id=str(order.id),
                price=order.price,
                currency=order.currency,
                from_user_id=str(buyer.id),
                from_user_name=buyer.name,
                from_user_avatar=buyer.profile_image_url,
            )
            await notification.insert()

            # Broadcast real-time notification via WebSocket/Socket.IO
            try:
                await broadcast_service.broadcast_notification(
                    user_id=str(seller.id),
                    notification_data={
                        "id": str(notification.id),
                        "type": notification.type.value,
                        "title": notification.title,
                        "body": notification.body,
                        "reference": notification.reference,
                        "orderId": str(order.id),
                        "price": notification.price,
                        "currency": notification.currency,
                        "fromUserId": str(buyer.id),
                        "fromUserName": buyer.name,
                        "fromUserAvatar": buyer.profile_image_url,
                        "createdAt": notification.created_at.isoformat(),
                    }
                )
            except Exception as e:
                logger.error(f"Failed to broadcast notification to {seller.id}: {e}")

            # Send push notification if user has FCM tokens
            if seller.fcm_tokens:
                for token in seller.fcm_tokens:
                    try:
                        await notify_buy_offer(
                            token=token,
                            listing_title=f"{order.brand} {order.model}",
                            offer_amount=order.price,
                            buyer_name=buyer.name,
                            currency=order.currency,
                            listing_id=order.reference,
                            offer_id=str(order.id),
                        )
                    except Exception as e:
                        logger.error(f"Failed to send push notification to {seller.id}: {e}")

            # Send email notification if email notifications enabled
            if seller.email_notifications_enabled:
                try:
                    await email_service.send_buy_order_received_email(
                        to_email=seller.email,
                        seller_name=seller.name,
                        buyer_name=buyer.name,
                        watch_brand=order.brand,
                        watch_model=order.model,
                        watch_reference=order.reference,
                        offer_price=order.price,
                        currency=order.currency,
                        order_id=str(order.id),
                    )
                except Exception as e:
                    logger.error(f"Failed to send email notification to {seller.email}: {e}")

        logger.info(f"Successfully notified {len(sellers)} sellers about buy order {order.id}")

    except Exception as e:
        logger.error(f"Error in notify_sellers_of_buy_order: {e}", exc_info=True)


async def notify_buyers_of_sell_order(
    order: Order,
    seller: User,
):
    """
    Background task to notify buyers when a sell order is placed.
    Finds all active buy orders for the same reference where the buyer's bid is >= the sell price
    (i.e., the buyer could immediately buy at or above their desired price).
    """
    try:
        logger.info(f"notify_buyers_of_sell_order called for order {order.id}, reference: {order.reference}, price: {order.price}")

        # Find all active buy orders for the same reference where bid >= sell price (excluding seller's own)
        buy_orders = await Order.find(
            Order.reference == order.reference,
            Order.order_type == OrderType.BUY,
            Order.status == OrderStatus.ACTIVE,
            Order.user_id != str(seller.id),
            Order.price >= order.price,  # Buyer is willing to pay at least the sell price
        ).to_list()

        logger.info(f"Found {len(buy_orders)} buy orders at or above sell price {order.price}")

        if not buy_orders:
            return

        # Get unique buyer IDs
        buyer_ids = list(set(o.user_id for o in buy_orders))
        buyers = await User.find({"_id": {"$in": [PydanticObjectId(uid) for uid in buyer_ids]}}).to_list()
        logger.info(f"Found {len(buyers)} unique buyers to notify")

        for buyer in buyers:
            # Get the buyer's highest bid for this reference
            buyer_order = next((o for o in buy_orders if o.user_id == str(buyer.id)), None)
            if not buyer_order:
                continue

            # Check if user has notifications enabled for price changes (new listings affect their bids)
            if not buyer.notifications_enabled or not buyer.notify_price_changes:
                logger.info(f"Skipping notification for buyer {buyer.id} - notifications disabled")
                continue

            # Create in-app notification
            notification = Notification(
                user_id=str(buyer.id),
                type=NotifType.BUY_ORDER_OFFER,
                title="New listing available",
                body=f"{seller.name} listed {order.brand} {order.model} at {order.currency} {order.price:,.0f}",
                reference=order.reference,
                order_id=str(order.id),
                from_user_id=str(seller.id),
                from_user_name=seller.name,
                from_user_avatar=seller.profile_image_url,
                price=order.price,
                currency=order.currency,
            )
            await notification.insert()
            logger.info(f"Created notification for buyer {buyer.id}: {notification.id}")

            # Broadcast real-time WebSocket notification
            await broadcast_service.broadcast_notification(
                user_id=str(buyer.id),
                notification_data={
                    "id": str(notification.id),
                    "type": "new_listing",
                    "title": notification.title,
                    "body": notification.body,
                    "reference": notification.reference,
                    "orderId": str(order.id),
                    "fromUserId": str(seller.id),
                    "fromUserName": seller.name,
                    "fromUserAvatar": seller.profile_image_url,
                    "price": order.price,
                    "currency": order.currency,
                    "createdAt": notification.created_at.isoformat(),
                }
            )

            # Send email notification if email notifications enabled
            if buyer.email_notifications_enabled:
                try:
                    await email_service.send_new_listing_notification(
                        to_email=buyer.email,
                        buyer_name=buyer.name,
                        seller_name=seller.name,
                        watch_brand=order.brand,
                        watch_model=order.model,
                        watch_reference=order.reference,
                        listing_price=order.price,
                        buyer_bid_price=buyer_order.price,
                        currency=order.currency,
                        order_id=str(order.id),
                    )
                    logger.info(f"Sent email notification to buyer {buyer.email}")
                except Exception as e:
                    logger.error(f"Failed to send email notification to {buyer.email}: {e}")

        logger.info(f"Successfully notified {len(buyers)} buyers about sell order {order.id}")

    except Exception as e:
        logger.error(f"Error in notify_buyers_of_sell_order: {e}", exc_info=True)


async def notify_sellers_of_lower_price(
    order: Order,
    seller: User,
):
    """
    Background task to notify existing sellers when a new sell order is placed at a lower price.
    Finds all active sell orders for the same reference with higher prices and notifies those sellers.
    """
    try:
        logger.info(f"notify_sellers_of_lower_price called for order {order.id}, reference: {order.reference}, price: {order.price}")

        # Find all active sell orders for the same reference with price higher than this order (excluding this seller)
        higher_priced_orders = await Order.find(
            Order.reference == order.reference,
            Order.order_type == OrderType.SELL,
            Order.status == OrderStatus.ACTIVE,
            Order.user_id != str(seller.id),
            Order.price > order.price,  # Only notify sellers with higher prices
        ).to_list()

        logger.info(f"Found {len(higher_priced_orders)} sell orders priced higher than {order.price}")

        if not higher_priced_orders:
            return

        # Get unique seller IDs
        seller_ids = list(set(o.user_id for o in higher_priced_orders))
        sellers = await User.find({"_id": {"$in": [PydanticObjectId(uid) for uid in seller_ids]}}).to_list()
        logger.info(f"Found {len(sellers)} unique sellers to notify")

        for other_seller in sellers:
            # Get this seller's order to know their price
            seller_order = next((o for o in higher_priced_orders if o.user_id == str(other_seller.id)), None)
            if not seller_order:
                continue

            # Check if user has notifications enabled for price changes
            if not other_seller.notifications_enabled or not other_seller.notify_price_changes:
                logger.info(f"Skipping notification for seller {other_seller.id} - notifications disabled")
                continue

            price_diff = seller_order.price - order.price

            # Create in-app notification
            notification = Notification(
                user_id=str(other_seller.id),
                type=NotifType.PRICE_UNDERCUT,
                title="Lower price listing",
                body=f"A new listing for {order.brand} {order.model} was posted at {order.currency} {order.price:,.0f} (€{price_diff:,.0f} below your price)",
                reference=order.reference,
                order_id=str(order.id),
                from_user_id=str(seller.id),
                from_user_name=seller.name,
                from_user_avatar=seller.profile_image_url,
                price=order.price,
                currency=order.currency,
            )
            await notification.insert()
            logger.info(f"Created price undercut notification for seller {other_seller.id}: {notification.id}")

            # Broadcast real-time WebSocket notification
            await broadcast_service.broadcast_notification(
                user_id=str(other_seller.id),
                notification_data={
                    "id": str(notification.id),
                    "type": "price_undercut",
                    "title": notification.title,
                    "body": notification.body,
                    "reference": notification.reference,
                    "orderId": str(order.id),
                    "fromUserId": str(seller.id),
                    "fromUserName": seller.name,
                    "fromUserAvatar": seller.profile_image_url,
                    "price": order.price,
                    "currency": order.currency,
                    "createdAt": notification.created_at.isoformat(),
                }
            )

        logger.info(f"Successfully notified {len(sellers)} sellers about lower price listing {order.id}")

    except Exception as e:
        logger.error(f"Error in notify_sellers_of_lower_price: {e}", exc_info=True)


async def trigger_watch_alerts(order: Order, creator: User):
    """Alert matching for a manually created order – delegates to the shared dispatcher
    (Activity entry + bundled push, redesign v3 §7/§11). The creator is never alerted about
    their own listing."""
    try:
        from app.services.alert_dispatch import dispatch_new_listings

        if not getattr(order, "ws_code", None) and order.reference:
            watch = await Watch.find_one(Watch.reference == order.reference)
            if watch and watch.ws_code:
                order.ws_code = watch.ws_code
                await order.save()
        if order.id:
            await dispatch_new_listings([str(order.id)], exclude_user_ids=[str(creator.id)])
    except Exception as e:
        logger.error(f"Error triggering watch alerts: {e}", exc_info=True)


async def _refresh_stats(*ws_codes: Optional[str]) -> None:
    """Order changed by hand: recompute that watch's market stats now instead of at the next
    daily FX refresh. Never fails the request."""
    from app.services.market_stats import recompute_for_safe

    codes = sorted({c for c in ws_codes if c})
    if codes:
        await recompute_for_safe(codes)


async def _refresh_all_stats() -> None:
    from app.services.market_stats import recompute_all

    try:
        await recompute_all()
    except Exception as exc:  # logged, never fails the request
        logger.exception("market_stats: full recompute failed: %s", exc)


@router.post("", response_model=OrderResponse)
async def create_order(
    order_data: OrderCreate,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    x_platform: Optional[str] = Header(None, alias="X-Platform"),
) -> Any:
    """Create a new buy/sell order"""

    order = Order(
        order_type=order_data.order_type,
        brand=order_data.brand,
        model=order_data.model,
        reference=order_data.reference,
        watch_id=order_data.watch_id,
        price=order_data.price,
        currency=order_data.currency,
        condition=order_data.condition,
        country_code=order_data.country_code,
        country_name=order_data.country_name,
        user_id=str(current_user.id),
        user_name=current_user.name,
        user_email=current_user.email,
        has_box=order_data.has_box,
        has_papers=order_data.has_papers,
        notes=order_data.notes,
        # Images
        images=order_data.images,
        # Extended watch details
        year=order_data.year,
        size=order_data.size,
        movement=order_data.movement,
        case_material=order_data.case_material,
        bracelet_material=order_data.bracelet_material,
        availability=order_data.availability,
        # Caliber information
        movement_type=order_data.movement_type,
        caliber=order_data.caliber,
        base_caliber=order_data.base_caliber,
        power_reserve=order_data.power_reserve,
        number_of_jewels=order_data.number_of_jewels,
        # Case information
        case_diameter=order_data.case_diameter,
        water_resistance=order_data.water_resistance,
        bezel_material=order_data.bezel_material,
        crystal=order_data.crystal,
        dial=order_data.dial,
        dial_numerals=order_data.dial_numerals,
        # Bracelet/strap information
        bracelet_color=order_data.bracelet_color,
        clasp_type=order_data.clasp_type,
        clasp_material=order_data.clasp_material,
    )
    order.usd_price = await fx_to_usd(order.price, order.currency)
    # A suspicious price is created held back (status HELD) and waits on the Approval page.
    await price_flags.check_new_orders([order])

    await order.insert()
    await _refresh_stats(order.ws_code)

    # Update order count on related watch models atomically
    await Watch.find(Watch.reference == order_data.reference).update_many(
        {"$inc": {"order_count": 1}}
    )

    # Log activity
    platform = x_platform or "web"
    activity_type = ActivityType.BUY_ORDER_PLACED if order_data.order_type == OrderType.BUY else ActivityType.SELL_ORDER_PLACED
    await log_activity(
        activity_type=activity_type,
        description=f"{current_user.name} placed a {order_data.order_type.value} order for {order_data.brand} {order_data.model} at {order_data.price} {order_data.currency}",
        user=current_user,
        entity_type=EntityType.ORDER,
        entity_id=str(order.id),
        metadata={
            "order_type": order_data.order_type.value,
            "brand": order_data.brand,
            "model": order_data.model,
            "reference": order_data.reference,
            "price": order_data.price,
            "currency": order_data.currency,
            "platform": platform,
        },
        platform=platform,
    )

    # If this is a BUY order, notify sellers with active sell orders for same reference
    if order_data.order_type == OrderType.BUY:
        # Run notification in background to not block the response
        asyncio.create_task(notify_sellers_of_buy_order(order, current_user))

    # If this is a SELL order, notify buyers with active buy orders at or above this price
    # and notify other sellers if this price is lower than theirs
    if order_data.order_type == OrderType.SELL:
        # Run notifications in background to not block the response
        asyncio.create_task(notify_buyers_of_sell_order(order, current_user))
        asyncio.create_task(notify_sellers_of_lower_price(order, current_user))

    asyncio.create_task(trigger_watch_alerts(order, current_user))

    return OrderResponse(
        id=str(order.id),
        order_type=order.order_type,
        brand=order.brand,
        model=order.model,
        reference=order.reference,
        watch_id=order.watch_id,
        price=order.price,
        currency=order.currency,
        condition=order.condition,
        firm_order=bool(getattr(order, 'firm_order', False)),
        country_code=order.country_code,
        country_name=order.country_name,
        user_id=order.user_id,
        user_name=order.user_name,
        status=order.status,
        has_box=order.has_box,
        has_papers=order.has_papers,
        notes=order.notes,
        remarks=getattr(order, 'remarks', None),
        cover_image=order.images[0] if order.images else None,
        images=order.images or [],
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


@router.get("/my-orders", response_model=List[OrderResponse])
async def get_my_orders(
    current_user: User = Depends(get_current_active_user),
    order_type: Optional[OrderType] = None,
    status_filter: Optional[OrderStatus] = None,
) -> Any:
    """Get current user's orders with best bid for sell orders"""

    query_conditions = [Order.user_id == str(current_user.id)]

    if order_type:
        query_conditions.append(Order.order_type == order_type)
    if status_filter:
        query_conditions.append(Order.status == status_filter)

    orders = await Order.find(*query_conditions).sort([("created_at", -1)]).to_list()

    # Get unique references to fetch best bids and price changes
    all_references = set(
        order.reference for order in orders
        if order.reference
    )

    # Fetch price changes from Watch models
    price_changes: dict[str, float] = {}
    if all_references:
        watches = await Watch.find(
            {"reference": {"$in": list(all_references)}}
        ).to_list()
        for watch in watches:
            price_changes[watch.reference] = watch.price_change or 0.0

    # Get unique references for sell orders to fetch best bids
    sell_order_references = set(
        order.reference for order in orders
        if order.order_type == OrderType.SELL and order.reference
    )

    # Batch-fetch highest buy order price for each reference using aggregation
    best_bids: dict[str, float] = {}
    if sell_order_references:
        best_bid_pipeline = [
            {"$match": {
                "reference": {"$in": list(sell_order_references)},
                "order_type": OrderType.BUY.value,
                "status": OrderStatus.ACTIVE.value,
            }},
            {"$group": {"_id": "$reference", "max_price": {"$max": "$price"}}},
        ]
        best_bid_raw = await Order.aggregate(best_bid_pipeline).to_list()
        for item in best_bid_raw:
            best_bids[item["_id"]] = item["max_price"]

    # Build response with best_bid and price_change
    result = []
    for order in orders:
        best_bid = None
        if order.order_type == OrderType.SELL and order.reference:
            best_bid = best_bids.get(order.reference)

        result.append(OrderResponse(
            id=str(order.id),
            order_type=order.order_type,
            brand=order.brand or "",
            model=order.model or "",
            reference=order.reference,
            watch_id=order.watch_id,
            price=order.price,
            currency=order.currency,
            condition=order.condition,
            firm_order=bool(getattr(order, 'firm_order', False)),
            country_code=getattr(order, 'country_code', None),
            country_name=getattr(order, 'country_name', None),
            user_id=order.user_id,
            user_name=order.user_name,
            status=order.status,
            has_box=getattr(order, 'has_box', False),
            has_papers=getattr(order, 'has_papers', False),
            notes=order.notes,
            remarks=getattr(order, 'remarks', None),
            cover_image=order.images[0] if order.images else None,
            images=order.images or [],
            created_at=order.created_at,
            updated_at=order.updated_at,
            best_bid=best_bid,
            price_change=price_changes.get(order.reference, 0.0) if order.reference else 0.0,
        ))

    return result


class OrderDetailResponse(BaseModel):
    """Detailed order response with user rating info"""
    id: str
    order_type: OrderType
    brand: str
    model: str
    reference: str
    watch_id: Optional[str] = None
    price: Optional[float] = None  # a buy request without a target has no price
    currency: Optional[str] = None
    condition: Optional[OrderCondition] = None
    condition_raw: Optional[str] = None
    firm_order: bool = False
    remarks: Optional[str] = None
    country_code: str
    country_name: Optional[str] = None
    user_id: str
    user_name: Optional[str] = None
    user_profile_image: Optional[str] = None
    user_rating: float = 0.0
    user_review_count: int = 0
    status: OrderStatus
    has_box: bool
    has_papers: bool
    notes: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    whatsapp_phone: Optional[str] = None
    # Used by clients to prefill the WhatsApp message ("Hi, is the {ws_code} {year} ...").
    ws_code: Optional[str] = None
    year: Optional[int] = None
    year_raw: Optional[str] = None
    watch_details: Optional[WatchDetailsResponse] = None
    price_change: Optional[float] = None


@router.get("/{order_id}", response_model=OrderDetailResponse)
async def get_order(
    order_id: str,
) -> Any:
    """Get a single order by ID (public)"""
    order = await Order.get(PydanticObjectId(order_id))

    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    # Get user info for rating and name
    user_profile_image = None
    user_rating = 0.0
    user_review_count = 0
    user_name = order.user_name  # Try from order first
    whatsapp_phone = None

    try:
        user = await User.get(PydanticObjectId(order.user_id))
        if user:
            user_profile_image = user.profile_image_url
            user_rating = user.average_rating
            user_review_count = user.review_count
            whatsapp_phone = user.whatsapp_phone if hasattr(user, 'whatsapp_phone') else None
            # If user_name not stored in order, get from user profile
            if not user_name:
                user_name = user.name
    except Exception:
        pass

    # Fetch price_change from Watch model
    price_change = 0.0
    if order.reference:
        watch = await Watch.find_one(Watch.reference == order.reference)
        if watch:
            price_change = watch.price_change or 0.0

    # Build watch_details from order fields — no fallback values, only actual stored data
    watch_details = WatchDetailsResponse(
        image_url=order.images[0] if order.images else None,
        images=order.images or [],
        # Basic information
        year=order.year,
        size=order.size,
        movement=order.movement,
        case_material=order.case_material,
        bracelet_material=order.bracelet_material,
        case_size=order.case_size if hasattr(order, 'case_size') else None,
        gender=order.gender,
        availability=order.availability,
        # Caliber information
        movement_type=order.movement_type,
        caliber=order.caliber,
        base_caliber=order.base_caliber,
        power_reserve=order.power_reserve,
        number_of_jewels=order.number_of_jewels,
        # Case information
        case_diameter=order.case_diameter,
        water_resistance=order.water_resistance,
        bezel_material=order.bezel_material,
        crystal=order.crystal,
        dial=order.dial,
        dial_numerals=order.dial_numerals,
        # Bracelet/strap information
        bracelet_color=order.bracelet_color,
        clasp_type=order.clasp_type,
        clasp_material=order.clasp_material,
        clasp=order.clasp_type,
    )

    return OrderDetailResponse(
        id=str(order.id),
        order_type=order.order_type,
        brand=order.brand,
        model=order.model,
        reference=order.reference,
        watch_id=order.watch_id,
        price=order.price,
        currency=order.currency,
        condition=order.condition,
        condition_raw=getattr(order, 'condition_raw', None),
        firm_order=bool(getattr(order, 'firm_order', False)),
        remarks=getattr(order, 'remarks', None),
        country_code=order.country_code,
        country_name=order.country_name,
        user_id=order.user_id,
        user_name=user_name,
        user_profile_image=user_profile_image,
        user_rating=user_rating,
        user_review_count=user_review_count,
        status=order.status,
        has_box=order.has_box,
        has_papers=order.has_papers,
        notes=order.notes,
        whatsapp_phone=whatsapp_phone,
        ws_code=order.ws_code,
        year=order.year,
        year_raw=getattr(order, 'year_raw', None),
        created_at=order.created_at,
        updated_at=order.updated_at,
        watch_details=watch_details,
        price_change=price_change,
    )


@router.patch("/{order_id}", response_model=OrderDetailResponse)
async def update_order(
    order_id: str,
    order_update: OrderUpdate,
    current_user: User = Depends(get_current_active_user),
    x_platform: Optional[str] = Header(None),
) -> Any:
    """Update own order"""

    order = await Order.get(PydanticObjectId(order_id))

    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    if order.user_id != str(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this order"
        )

    old_ws_code = order.ws_code
    # Update fields if provided
    update_data = order_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(order, field, value)
    if "price" in update_data or "currency" in update_data:
        order.usd_price = await fx_to_usd(order.price, order.currency)

    order.updated_at = datetime.utcnow()
    if update_data.keys() & {"price", "currency", "year", "watch_month", "condition"}:
        order.hand_edited_at = order.updated_at
    await order.save()
    await _refresh_stats(old_ws_code, order.ws_code)

    # Log activity
    platform = x_platform or "web"
    await log_activity(
        activity_type=ActivityType.WATCH_UPDATED,
        description=f"{current_user.name} updated their {order.order_type.value} order for {order.brand} {order.model}",
        user=current_user,
        entity_type=EntityType.ORDER,
        entity_id=str(order.id),
        platform=platform,
        metadata={
            "order_type": order.order_type.value,
            "brand": order.brand,
            "model": order.model,
            "reference": order.reference,
            "price": order.price,
            "updated_fields": list(update_data.keys()),
        }
    )

    # Build watch_details from order fields — no fallback values
    watch_details = WatchDetailsResponse(
        image_url=order.images[0] if order.images else None,
        images=order.images or [],
        year=order.year,
        size=order.size,
        movement=order.movement,
        case_material=order.case_material,
        bracelet_material=order.bracelet_material,
        case_size=order.case_size if hasattr(order, 'case_size') else None,
        gender=order.gender,
        availability=order.availability,
        movement_type=order.movement_type,
        caliber=order.caliber,
        base_caliber=order.base_caliber,
        power_reserve=order.power_reserve,
        number_of_jewels=order.number_of_jewels,
        case_diameter=order.case_diameter,
        water_resistance=order.water_resistance,
        bezel_material=order.bezel_material,
        crystal=order.crystal,
        dial=order.dial,
        dial_numerals=order.dial_numerals,
        bracelet_color=order.bracelet_color,
        clasp_type=order.clasp_type,
        clasp_material=order.clasp_material,
        clasp=order.clasp_type,
    )

    return OrderDetailResponse(
        id=str(order.id),
        order_type=order.order_type,
        brand=order.brand,
        model=order.model,
        reference=order.reference,
        watch_id=order.watch_id,
        price=order.price,
        currency=order.currency,
        condition=order.condition,
        firm_order=bool(getattr(order, 'firm_order', False)),
        country_code=order.country_code,
        country_name=order.country_name,
        user_id=order.user_id,
        user_name=current_user.name,
        user_profile_image=current_user.profile_image_url,
        user_rating=0.0,
        user_review_count=0,
        status=order.status,
        has_box=order.has_box,
        has_papers=order.has_papers,
        notes=order.notes,
        created_at=order.created_at,
        updated_at=order.updated_at,
        watch_details=watch_details,
    )


@router.delete("/{order_id}")
async def cancel_order(
    order_id: str,
    current_user: User = Depends(get_current_active_user),
    x_platform: Optional[str] = Header(None),
) -> Any:
    """Cancel own order"""

    order = await Order.get(PydanticObjectId(order_id))

    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    if order.user_id != str(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to cancel this order"
        )

    # Store order details for logging before changing status
    order_type = order.order_type.value
    brand = order.brand
    model = order.model
    reference = order.reference
    price = order.price

    order.status = OrderStatus.COMPLETED
    order.updated_at = datetime.utcnow()
    await order.save()
    await _refresh_stats(order.ws_code)

    # Log activity
    platform = x_platform or "web"
    await log_activity(
        activity_type=ActivityType.ORDER_CANCELLED,
        description=f"{current_user.name} cancelled their {order_type} order for {brand} {model}",
        user=current_user,
        entity_type=EntityType.ORDER,
        entity_id=str(order.id),
        platform=platform,
        metadata={
            "order_type": order_type,
            "brand": brand,
            "model": model,
            "reference": reference,
            "price": price,
        }
    )

    return {"message": "Order cancelled successfully"}


@router.post("/{order_id}/mark-sold", response_model=OrderResponse)
async def mark_order_as_sold(
    order_id: str,
    current_user: User = Depends(get_current_active_user),
    x_platform: Optional[str] = Header(None),
) -> Any:
    """Mark own sell order as sold (removes from inventory)"""

    order = await Order.get(PydanticObjectId(order_id))

    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    if order.user_id != str(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to modify this order"
        )

    if order.order_type != OrderType.SELL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only sell orders can be marked as sold"
        )

    order.status = OrderStatus.COMPLETED
    order.updated_at = datetime.utcnow()
    await order.save()
    await _refresh_stats(order.ws_code)

    # Log activity
    platform = x_platform or "web"
    await log_activity(
        activity_type=ActivityType.WATCH_SOLD,
        description=f"{current_user.name} marked {order.brand} {order.model} as sold for {order.price} {order.currency}",
        user=current_user,
        entity_type=EntityType.ORDER,
        entity_id=str(order.id),
        platform=platform,
        metadata={
            "order_type": order.order_type.value,
            "brand": order.brand,
            "model": order.model,
            "reference": order.reference,
            "price": order.price,
            "currency": order.currency,
        }
    )

    return OrderResponse(
        id=str(order.id),
        order_type=order.order_type,
        brand=order.brand,
        model=order.model,
        reference=order.reference,
        watch_id=order.watch_id,
        price=order.price,
        currency=order.currency,
        condition=order.condition,
        firm_order=bool(getattr(order, 'firm_order', False)),
        country_code=order.country_code,
        country_name=order.country_name,
        user_id=order.user_id,
        user_name=order.user_name,
        status=order.status,
        has_box=order.has_box,
        has_papers=order.has_papers,
        notes=order.notes,
        remarks=getattr(order, 'remarks', None),
        cover_image=order.images[0] if order.images else None,
        images=order.images or [],
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


@router.post("/{order_id}/mark-completed", response_model=OrderResponse)
async def mark_order_as_completed(
    order_id: str,
    current_user: User = Depends(get_current_active_user),
    x_platform: Optional[str] = Header(None),
) -> Any:
    """Mark own buy order as completed (removes from order book)"""

    order = await Order.get(PydanticObjectId(order_id))

    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    if order.user_id != str(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to modify this order"
        )

    if order.order_type != OrderType.BUY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only buy orders can be marked as completed"
        )

    order.status = OrderStatus.COMPLETED
    order.updated_at = datetime.utcnow()
    await order.save()
    await _refresh_stats(order.ws_code)

    # Log activity
    platform = x_platform or "web"
    await log_activity(
        activity_type=ActivityType.ORDER_COMPLETED,
        description=f"{current_user.name} marked buy order for {order.brand} {order.model} as completed",
        user=current_user,
        entity_type=EntityType.ORDER,
        entity_id=str(order.id),
        platform=platform,
        metadata={
            "order_type": order.order_type.value,
            "brand": order.brand,
            "model": order.model,
            "reference": order.reference,
            "price": order.price,
            "currency": order.currency,
        }
    )

    return OrderResponse(
        id=str(order.id),
        order_type=order.order_type,
        brand=order.brand,
        model=order.model,
        reference=order.reference,
        watch_id=order.watch_id,
        price=order.price,
        currency=order.currency,
        condition=order.condition,
        firm_order=bool(getattr(order, 'firm_order', False)),
        country_code=order.country_code,
        country_name=order.country_name,
        user_id=order.user_id,
        user_name=order.user_name,
        status=order.status,
        has_box=order.has_box,
        has_papers=order.has_papers,
        notes=order.notes,
        remarks=getattr(order, 'remarks', None),
        cover_image=order.images[0] if order.images else None,
        images=order.images or [],
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


# ============== ADMIN ENDPOINTS ==============

@router.get("/admin/all", response_model=List[OrderResponse])
async def admin_list_all_orders(
    current_admin: User = Depends(get_current_admin_user),
    skip: int = 0,
    limit: int = 100,
    order_type: Optional[OrderType] = None,
    status_filter: Optional[OrderStatus] = None,
    reference: Optional[str] = None,
) -> Any:
    """List all orders (Admin only)"""

    query_conditions = []

    if order_type:
        query_conditions.append(Order.order_type == order_type)
    if status_filter:
        query_conditions.append(Order.status == status_filter)
    if reference:
        query_conditions.append(Order.reference == reference)

    if query_conditions:
        orders = await Order.find(*query_conditions).sort([("created_at", -1)]).skip(skip).limit(limit).to_list()
    else:
        orders = await Order.find_all().sort([("created_at", -1)]).skip(skip).limit(limit).to_list()

    return [
        OrderResponse(
            id=str(order.id),
            order_type=order.order_type,
            brand=order.brand,
            model=order.model,
            reference=order.reference,
            watch_id=order.watch_id,
            price=order.price,
            currency=order.currency,
            condition=order.condition,
            firm_order=bool(getattr(order, 'firm_order', False)),
            country_code=order.country_code,
            country_name=order.country_name,
            user_id=order.user_id,
            user_name=order.user_name,
            status=order.status,
            has_box=order.has_box,
            has_papers=order.has_papers,
            notes=order.notes,
            remarks=getattr(order, 'remarks', None),
            cover_image=order.images[0] if order.images else None,
            images=order.images or [],
            created_at=order.created_at,
            updated_at=order.updated_at,
        )
        for order in orders
    ]


@router.delete("/admin/{order_id}")
async def admin_delete_order(
    order_id: str,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Delete an order (Admin only)"""

    order = await Order.get(PydanticObjectId(order_id))

    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    await order.delete()
    await _refresh_stats(order.ws_code)

    return {"message": "Order deleted successfully"}


@router.delete("/admin/bulk/all")
async def admin_delete_all_orders(
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Delete ALL orders (Admin only)"""
    result = await Order.find_all().delete()
    await _refresh_all_stats()
    count = result.deleted_count if result else 0
    return {"message": f"Deleted {count} orders"}


@router.delete("/admin/bulk/ws-code/{ws_code}")
async def admin_delete_orders_by_ws_code(
    ws_code: str,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Delete all orders for a specific ws_code (Admin only)"""
    result = await Order.find(Order.ws_code == ws_code).delete()
    await _refresh_stats(ws_code)
    count = result.deleted_count if result else 0
    return {"message": f"Deleted {count} orders for ws_code '{ws_code}'"}


@router.post("/admin/maintenance/fix-country-names")
async def admin_fix_country_names(
    dry_run: bool = Query(True),
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Fill ``country_name`` with the full name where it is empty, a country code, or not the
    canonical name of the order's country code (UAE and UK are the only short forms).

    Run with ``dry_run=true`` first (counts per code and before -> after, nothing changes),
    then ``dry_run=false``. Idempotent; codes that are not known countries are only reported."""
    from app.services.country_backfill import fix_order_country_names

    return await fix_order_country_names(dry_run=dry_run)


@router.post("/admin/maintenance/collapse-duplicate-offers")
async def admin_collapse_duplicate_offers(
    dry_run: bool = Query(True),
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """One offer per dealer line: for each dealer + watch + source line keep the newest reading and
    expire the older versions and exact copies (set ``superseded_by``, nothing is deleted).

    Run with ``dry_run=true`` first (counts per reason plus samples, nothing changes), then
    ``dry_run=false``. Idempotent: a second run finds nothing."""
    from app.services.offer_dedupe import collapse_duplicates

    return await collapse_duplicates(dry_run=dry_run)


@router.post("/admin/maintenance/reread-offers")
async def admin_reread_offers(
    dry_run: bool = Query(True),
    limit: Optional[int] = Query(None, ge=1, description="Only look at the first N active imported offers"),
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Re-read the active imported sell offers with the CURRENT generator rules and correct the stored
    reading where it differs: condition, price after discount, year / month, remarks.

    The dealer's own line is read again (in a whole message: the offer's own line, with the section
    header above it); a line that cannot be told apart is skipped. ws_code, phone and currency never
    change. Run with ``dry_run=true`` first (counts per field, skips by reason, before/after samples),
    then ``dry_run=false``; market stats are recomputed for the watches touched. Idempotent."""
    from app.services.offer_reread import reread_offers

    return await reread_offers(dry_run=dry_run, limit=limit)


@router.get("/admin/stats")
async def admin_order_stats(
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Get order statistics (Admin only)"""

    # Use aggregation instead of loading all orders into memory
    stats_pipeline = [
        {"$facet": {
            "by_status": [{"$group": {"_id": "$status", "count": {"$sum": 1}}}],
            "by_type": [{"$group": {"_id": "$order_type", "count": {"$sum": 1}}}],
            "unique_refs": [{"$group": {"_id": "$reference"}}, {"$count": "count"}],
            "total": [{"$count": "count"}],
        }}
    ]
    result = await Order.aggregate(stats_pipeline).to_list()
    facets = result[0] if result else {"by_status": [], "by_type": [], "unique_refs": [], "total": []}

    status_map = {item["_id"]: item["count"] for item in facets["by_status"]}
    type_map = {item["_id"]: item["count"] for item in facets["by_type"]}
    total = facets["total"][0]["count"] if facets["total"] else 0
    unique_refs = facets["unique_refs"][0]["count"] if facets["unique_refs"] else 0

    stats = {
        "total_orders": total,
        "active_orders": status_map.get(OrderStatus.ACTIVE.value, status_map.get(OrderStatus.ACTIVE, 0)),
        "completed_orders": status_map.get(OrderStatus.COMPLETED.value, status_map.get(OrderStatus.COMPLETED, 0)),
        "buy_orders": type_map.get(OrderType.BUY.value, type_map.get(OrderType.BUY, 0)),
        "sell_orders": type_map.get(OrderType.SELL.value, type_map.get(OrderType.SELL, 0)),
        "unique_references": unique_refs,
    }

    return stats


@router.get("/admin/export-csv")
async def admin_export_orders_csv(
    current_admin: User = Depends(get_current_admin_user),
    reference: Optional[str] = None,
) -> Any:
    """Export orders as CSV (Admin only). Optionally filter by reference."""

    query_conditions = []
    if reference:
        query_conditions.append(Order.reference == reference)

    if query_conditions:
        orders = await Order.find(*query_conditions).sort([("created_at", -1)]).to_list()
    else:
        orders = await Order.find_all().sort([("created_at", -1)]).to_list()

    # Build a map of reference -> Watch for parent watch data
    refs = list(set(o.reference for o in orders if o.reference))
    watch_map = {}
    if refs:
        watches = await Watch.find({"reference": {"$in": refs}, "status": {"$ne": "completed"}}).to_list()
        for w in watches:
            if w.reference and w.reference not in watch_map:
                watch_map[w.reference] = w

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Reference", "Brand", "Model", "Collection", "OEM-References", "Dial",
        "Bracelet", "WS-Code", "Aliases", "Description", "Order Type",
        "Price", "Currency", "Condition", "Country", "User Name",
        "Has Box", "Has Papers", "Notes", "Created At", "Match Rule",
    ])

    for order in orders:
        watch = watch_map.get(order.reference)
        writer.writerow([
            order.reference,
            order.brand,
            order.model,
            getattr(watch, "collection", "") or "",
            ", ".join(getattr(watch, "oem_references", []) or []),
            getattr(watch, "dial", "") or "",
            getattr(watch, "bracelet", "") or "",
            getattr(watch, "ws_code", "") or "",
            ", ".join(getattr(watch, "aliases", []) or []),
            getattr(watch, "description", "") or "",
            order.order_type.value.upper(),
            order.price,
            order.currency,
            order.condition.value if order.condition else "",
            order.country_name or order.country_code,
            order.user_name or "",
            "Yes" if order.has_box else "No",
            "Yes" if order.has_papers else "No",
            order.notes or "",
            order.created_at.isoformat() if order.created_at else "",
            getattr(order, "match_rule_id", None) or "",
        ])

    output.seek(0)
    filename = f"orders-{reference}.csv" if reference else "orders-all.csv"
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/admin/by-reference/{reference:path}", response_model=List[OrderResponse])
async def admin_get_orders_by_reference(
    reference: str,
    current_admin: User = Depends(get_current_admin_user),
    order_type: Optional[OrderType] = None,
    status_filter: Optional[OrderStatus] = None,
    ws_code: Optional[str] = Query(default=None),
) -> Any:
    """Get all orders for a specific watch reference or ws_code (Admin only)"""

    # If ws_code is provided, filter by ws_code for exact watch variant matching
    # Strict: filter by ws_code only. Falling back to reference would collapse
    # distinct variants (e.g. 5205R Green vs 5205R Black) into one list.
    # The caller is expected to pass the ws_code; if absent, use the {reference}
    # path value as the ws_code and do NOT broaden to Order.reference matching.
    lookup_ws = ws_code or reference
    query_conditions = [Order.ws_code == lookup_ws]

    if order_type:
        query_conditions.append(Order.order_type == order_type)
    if status_filter:
        query_conditions.append(Order.status == status_filter)

    orders = await Order.find(*query_conditions).sort([("created_at", -1)]).to_list()

    return [
        OrderResponse(
            id=str(order.id),
            order_type=order.order_type,
            brand=order.brand,
            model=order.model,
            reference=order.reference,
            watch_id=order.watch_id,
            price=order.price,
            currency=order.currency,
            condition=order.condition,
            firm_order=bool(getattr(order, 'firm_order', False)),
            country_code=order.country_code,
            country_name=order.country_name,
            user_id=order.user_id,
            user_name=order.user_name,
            status=order.status,
            has_box=order.has_box,
            has_papers=order.has_papers,
            notes=order.notes,
            remarks=getattr(order, 'remarks', None),
            cover_image=order.images[0] if order.images else None,
            images=order.images or [],
            created_at=order.created_at,
            updated_at=order.updated_at,
        )
        for order in orders
    ]


class AdminOrderCreate(BaseModel):
    order_type: OrderType
    brand: str
    model: str
    reference: str
    watch_id: Optional[str] = None
    price: float
    currency: str = "EUR"
    condition: OrderCondition = OrderCondition.UNWORN
    country_code: str = "CH"
    country_name: Optional[str] = None
    has_box: bool = False
    has_papers: bool = False
    notes: Optional[str] = None
    user_id: Optional[str] = None
    user_name: Optional[str] = None
    # Catalog fields
    collection: Optional[str] = None
    oem_references: List[str] = []
    dial: Optional[str] = None
    bracelet: Optional[str] = None
    ws_code: Optional[str] = None
    aliases: List[str] = []
    description: Optional[str] = None
    whatsapp_phone: Optional[str] = None
    created_at: Optional[datetime] = None


@router.post("/admin/create", response_model=OrderResponse)
async def admin_create_order(
    order_data: AdminOrderCreate,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Create an order as admin (Admin only)"""

    # If no user specified, use admin as the user
    user_id = order_data.user_id or str(current_admin.id)
    user_name = order_data.user_name or current_admin.name
    user_email = current_admin.email if not order_data.user_id else None

    # If user_id provided, try to get user's email
    if order_data.user_id:
        try:
            user = await User.get(PydanticObjectId(order_data.user_id))
            if user:
                user_email = user.email
                if not order_data.user_name:
                    user_name = user.name
        except Exception:
            pass

    order_kwargs = dict(
        order_type=order_data.order_type,
        brand=order_data.brand,
        model=order_data.model,
        reference=order_data.reference,
        watch_id=order_data.watch_id,
        price=order_data.price,
        currency=order_data.currency,
        condition=order_data.condition,
        country_code=order_data.country_code,
        country_name=order_data.country_name,
        user_id=user_id,
        user_name=user_name,
        user_email=user_email,
        has_box=order_data.has_box,
        has_papers=order_data.has_papers,
        notes=order_data.notes,
        collection=order_data.collection,
        oem_references=order_data.oem_references,
        dial=order_data.dial,
        bracelet=order_data.bracelet,
        ws_code=order_data.ws_code,
        aliases=order_data.aliases,
        description=order_data.description,
        whatsapp_phone=order_data.whatsapp_phone,
    )
    if order_data.created_at:
        order_kwargs["created_at"] = order_data.created_at
    order = Order(**order_kwargs)
    order.usd_price = await fx_to_usd(order.price, order.currency)
    # A suspicious price is created held back (status HELD) and waits on the Approval page.
    await price_flags.check_new_orders([order])

    await order.insert()
    await _refresh_stats(order.ws_code)

    # Update order count on related watch models atomically
    await Watch.find(Watch.reference == order_data.reference).update_many(
        {"$inc": {"order_count": 1}}
    )

    return OrderResponse(
        id=str(order.id),
        order_type=order.order_type,
        brand=order.brand,
        model=order.model,
        reference=order.reference,
        watch_id=order.watch_id,
        price=order.price,
        currency=order.currency,
        condition=order.condition,
        firm_order=bool(getattr(order, 'firm_order', False)),
        country_code=order.country_code,
        country_name=order.country_name,
        user_id=order.user_id,
        user_name=order.user_name,
        status=order.status,
        has_box=order.has_box,
        has_papers=order.has_papers,
        notes=order.notes,
        remarks=getattr(order, 'remarks', None),
        cover_image=order.images[0] if order.images else None,
        images=order.images or [],
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


# USD prices come from the central FX table (app.services.fx); every order's usd_price
# is recomputed after each daily rate refresh, so there is no manual populate endpoint.


@router.patch("/admin/{order_id}", response_model=OrderResponse)
async def admin_update_order(
    order_id: str,
    order_update: OrderUpdate,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Update any order (Admin only)"""

    order = await Order.get(PydanticObjectId(order_id))

    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    old_ws_code = order.ws_code
    # Update fields if provided
    update_data = order_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(order, field, value)
    if "price" in update_data or "currency" in update_data:
        order.usd_price = await fx_to_usd(order.price, order.currency)

    order.updated_at = datetime.utcnow()
    if update_data.keys() & {"price", "currency", "year", "watch_month", "condition"}:
        order.hand_edited_at = order.updated_at
    await order.save()
    await _refresh_stats(old_ws_code, order.ws_code)

    return OrderResponse(
        id=str(order.id),
        order_type=order.order_type,
        brand=order.brand,
        model=order.model,
        reference=order.reference,
        watch_id=order.watch_id,
        price=order.price,
        currency=order.currency,
        condition=order.condition,
        firm_order=bool(getattr(order, 'firm_order', False)),
        country_code=order.country_code,
        country_name=order.country_name,
        user_id=order.user_id,
        user_name=order.user_name,
        status=order.status,
        has_box=order.has_box,
        has_papers=order.has_papers,
        notes=order.notes,
        remarks=getattr(order, 'remarks', None),
        cover_image=order.images[0] if order.images else None,
        images=order.images or [],
        created_at=order.created_at,
        updated_at=order.updated_at,
    )
