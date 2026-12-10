"""Shared test fixtures.

MongoDB is stubbed with mongomock-motor so the suite runs without a server.
Beanie is initialised against that stub, which covers the document CRUD,
bulk_write upserts and aggregation pipelines the bridge endpoints rely on.
"""

import asyncio
import os
import sys
from pathlib import Path

import pytest
import pytest_asyncio

# Make `app` importable when pytest is run from anywhere.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

# Keep tests off any real service before app modules read settings.
os.environ.setdefault("OPENAI_API_KEY", "")
os.environ.setdefault("WHATSAPP_BRIDGE_TOKEN", "test-bridge-token")
# Pipeline files stay in the in-memory GridFS; never Firebase Storage from a test.
os.environ["PIPELINE_FILES_IN_FIREBASE"] = "false"
# No per-process cache of stored WS code spellings in tests (each test has its own database).
os.environ["ORDER_SPELLINGS_CACHE_SECONDS"] = "0"
# The deferred market-stats recompute runs in this process in tests (no spawned child, no real Mongo).
os.environ["MARKET_STATS_RECOMPUTE_PROCESS"] = "false"


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture
async def db():
    """Initialise Beanie against an in-memory Mongo stub, fresh per test."""
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.whatsapp_bridge import BridgeMessage, BridgeStatus
    # The scheduled ingest writes a WhatsAppImport record for its audit trail.
    from app.models.whatsapp_import import WhatsAppImport

    client = AsyncMongoMockClient()
    await init_beanie(
        database=client["watchsphere_test"],
        document_models=[BridgeMessage, BridgeStatus, WhatsAppImport],
    )
    yield client


@pytest.fixture
def admin_user():
    """A stand-in admin for dependency overrides."""
    from app.models.user import User

    user = User.model_construct(
        email="admin@watchsphere.io",
        name="Test Admin",
        role="admin",
    )
    # Documents built with model_construct have no id; the endpoints only ever
    # stringify it for run bookkeeping.
    user.id = None
    return user


@pytest.fixture
def api(db, admin_user):
    """A minimal app exposing only the bridge router.

    main.py mounts Socket.IO and opens a real Mongo connection on startup;
    neither is under test here, so the router is mounted standalone.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import whatsapp_bridge
    from app.core.deps import get_current_admin_user

    application = FastAPI()
    application.include_router(whatsapp_bridge.router, prefix="/whatsapp-bridge")
    application.dependency_overrides[get_current_admin_user] = lambda: admin_user

    with TestClient(application) as client:
        yield client


@pytest.fixture(autouse=True)
def _clear_market_caches():
    """Market counts and brand tabs are cached in memory; every test starts empty."""
    from app.api.v1.endpoints import market_browse
    from app.services import market_cards

    market_cards.clear_count_cache()
    market_browse.clear_brand_tabs_cache()
    market_browse.clear_ranking_cache()
    from app.api.v1.endpoints import orders

    orders.clear_book_summary_cache()
    yield
    market_cards.clear_count_cache()
    market_browse.clear_brand_tabs_cache()
    market_browse.clear_ranking_cache()


@pytest.fixture(autouse=True)
def _single_step_ai_review(monkeypatch):
    """Tests written for the one-model review keep it; tests of the screen step enable it themselves."""
    from app.core.config import settings
    monkeypatch.setattr(settings, "AI_REVIEW_SCREEN_MODEL", "")
