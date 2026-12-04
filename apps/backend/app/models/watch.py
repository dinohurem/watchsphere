from beanie import Document, Link
from pydantic import Field
from datetime import datetime
from enum import Enum
from typing import Optional, List, Dict
from app.models.user import User


class WatchCondition(str, Enum):
    NEW = "new"
    EXCELLENT = "excellent"
    GOOD = "good"
    FAIR = "fair"
    NOS = "nos"  # New Old Stock


class WatchStatus(str, Enum):
    DRAFT = "draft"
    ACTIVE = "active"


class Watch(Document):
    # Basic info
    brand: str = Field(..., index=True)
    model: str
    reference: Optional[str] = None  # Reference number (e.g., 126610LN)

    # Pricing (optional — price derived from orders)
    price: float = 0
    currency: str = "EUR"

    # Condition & Details (optional — live on orders now)
    condition: Optional[WatchCondition] = None
    year: Optional[int] = None
    serial_number: Optional[str] = Field(None, unique=True)
    description: Optional[str] = None

    # New catalog fields
    collection: Optional[str] = None
    oem_references: List[str] = Field(default_factory=list)
    dial: Optional[str] = None
    bracelet: Optional[str] = None
    ws_code: Optional[str] = None
    aliases: List[str] = Field(default_factory=list)

    # Images - URLs to Firebase Storage
    images: List[str] = Field(default_factory=list)  # Full-size image URLs
    image_thumbnails: List[str] = Field(default_factory=list)  # Thumbnail URLs
    image_paths: List[str] = Field(default_factory=list)  # Storage paths for deletion
    cover_image: Optional[str] = None  # Primary display image
    cover_image_thumbnail: Optional[str] = None

    # Official list prices per country (bulk/edit spec §6). Keys are the 13 country codes in
    # app.core.market_constants.LIST_PRICE_COUNTRIES (HK, DE, AE, US, GB, CN, CH, IT, ES, AT,
    # FR, JP, SG); values are in that country's fixed currency. Missing key = "No data".
    list_prices: Dict[str, float] = Field(default_factory=dict)
    # Discontinued → app shows "Discontinued" for every country instead of a list price.
    discontinued: bool = False
    # Matching rules (Kenan, Dec 2026): an offer whose year is outside the production years,
    # or whose USD price is outside floor / ceiling, goes to review instead of becoming an order.
    produced_from: Optional[int] = None
    produced_until: Optional[int] = None
    price_floor: Optional[float] = None  # USD
    price_ceiling: Optional[float] = None  # USD

    # Status & Visibility
    status: WatchStatus = WatchStatus.DRAFT
    featured: bool = False

    # Ownership
    dealer_id: str = Field(..., index=True)
    dealer_name: Optional[str] = None  # Denormalized for display

    # Stats
    views: int = 0
    order_count: int = 0  # Total buy/sell orders for trending calculation

    # Market/Trending
    trending: bool = False  # Admin can manually flag watches as trending
    is_popular_search: bool = False  # Admin can flag watches as popular searches
    price_history: List[float] = Field(default_factory=list)  # Historical prices for charts
    price_change: float = 0.0  # Percentage change

    # Timestamps
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: Optional[datetime] = None
    published_at: Optional[datetime] = None

    class Settings:
        name = "watches"
        indexes = [
            "brand",
            "dealer_id",
            "serial_number",
            "status",
            "reference",
            # Join key for CSV import, the order book, watchlists and alerts.
            "ws_code",
            "oem_references",
            "aliases",
            "order_count",
            "trending",
            "featured",
            [("status", 1), ("order_count", -1)],
            [("status", 1), ("trending", -1), ("order_count", -1)],
            [("status", 1), ("featured", -1), ("order_count", -1)],
            [("status", 1), ("views", -1)],
            [("status", 1), ("created_at", -1)],
        ]

    class Config:
        json_schema_extra = {
            "example": {
                "brand": "Rolex",
                "model": "Submariner",
                "reference": "126610LN",
                "price": 12500.00,
                "currency": "USD",
                "condition": "excellent",
                "year": 2020,
                "serial_number": "12345ABC",
                "description": "Beautiful Rolex Submariner in excellent condition",
                "images": ["https://example.com/image1.jpg"],
                "status": "active"
            }
        }
