"""Matching rules (Kenan's spec, Dec 2026): admin-maintained rules that run after the AI match
and confirm, change or block its result. Stored in the same shape as the JSONL import/export."""
from datetime import datetime
from typing import List, Optional

from beanie import Document
from pydantic import BaseModel, Field


class RuleScope(BaseModel):
    ws_code: List[str] = Field(default_factory=list)
    reference: Optional[str] = None
    brand: Optional[str] = None  # "*" = every brand


class RuleWhen(BaseModel):
    text_any: List[str] = Field(default_factory=list)
    text_all: List[str] = Field(default_factory=list)
    text_none: List[str] = Field(default_factory=list)
    year_min: Optional[int] = None
    year_max: Optional[int] = None
    price_min: Optional[float] = None
    price_max: Optional[float] = None
    currency: Optional[str] = None  # of price_min / price_max; default USD
    side: Optional[str] = None  # WTS | WTB
    group: Optional[str] = None
    dealer_number: Optional[str] = None
    dealer_country: Optional[str] = None


class RuleThen(BaseModel):
    action: str  # assign | forbid | review | ignore | by_price
    ws_code: Optional[str] = None  # assign
    tolerance: Optional[float] = None  # by_price, percent (default 10)


class MatchingRule(Document):
    rule_id: str = Field(..., description='The "id" of the JSONL file')
    name: Optional[str] = None
    active: bool = True
    priority: int = 100
    note: Optional[str] = None
    scope: RuleScope = Field(default_factory=RuleScope)
    when: RuleWhen = Field(default_factory=RuleWhen)
    then: RuleThen
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

    class Settings:
        name = "matching_rules"
        indexes = ["rule_id", "active"]


class MatchingRuleHit(Document):
    """How often a rule decided, per UTC day (the page shows the last 7 days)."""
    rule_id: str
    day: str  # YYYY-MM-DD
    hits: int = 0

    class Settings:
        name = "matching_rule_hits"
        indexes = [[("rule_id", 1), ("day", 1)]]
