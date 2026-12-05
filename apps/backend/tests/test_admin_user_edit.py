"""Admin user edit: email / phone / role / country / city and the admin-only name and
remarks. Covers auth, validation, conflicts, the activity log and that the admin-only
fields never reach non-admin responses."""
import re
from pathlib import Path

import pytest
import pytest_asyncio


@pytest_asyncio.fixture
async def users_db():
    from beanie import init_beanie
    from mongomock_motor import AsyncMongoMockClient

    from app.models.activity_log import ActivityLog
    from app.models.user import User, UserRole

    client = AsyncMongoMockClient()
    await init_beanie(database=client["users"], document_models=[User, ActivityLog])
    # mongomock ignores the partial filter on username_unique, so each user gets one.
    admin = User(email="admin@watchsphere.io", name="Admin", role=UserRole.ADMIN, approved=True, verified=True,
                 username="admin")
    await admin.insert()
    dealer = User(email="dealer@example.com", name="Dealer", role=UserRole.DEALER, approved=True,
                  verified=True, whatsapp_phone="+38761111111", username="dealer")
    await dealer.insert()
    other = User(email="Taken@Example.com", name="Other", role=UserRole.COLLECTOR, approved=True,
                 whatsapp_phone="+38762222222", username="other")
    await other.insert()
    return {"admin": admin, "dealer": dealer, "other": other}


def _client(users, as_user):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import admin, profile
    from app.core.deps import get_current_user

    application = FastAPI()
    application.include_router(admin.router, prefix="/admin")
    application.include_router(profile.router, prefix="/profile")
    # The real admin / active-user checks run on top of this.
    application.dependency_overrides[get_current_user] = lambda: as_user
    return TestClient(application)


@pytest.fixture
def admin_api(users_db):
    with _client(users_db, users_db["admin"]) as client:
        yield client


@pytest.fixture
def dealer_api(users_db):
    with _client(users_db, users_db["dealer"]) as client:
        yield client


def test_admin_edits_all_fields_and_it_is_logged(admin_api, users_db):
    import asyncio

    from app.models.activity_log import ActivityLog

    uid = str(users_db["dealer"].id)
    r = admin_api.patch(f"/admin/users/{uid}", json={
        "email": "new.dealer@example.com", "whatsapp_phone": "00387 63 333 333",
        "country": " Bosnia and Herzegovina ", "city": "Sarajevo",
        "admin_name": "Amir (Sarajevo shop)", "admin_remarks": "Pays fast. Prefers WhatsApp.",
        "role": "admin",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["email"] == "new.dealer@example.com"
    assert body["whatsapp_phone"] == "+38763333333"
    assert body["country"] == "Bosnia and Herzegovina"
    assert body["city"] == "Sarajevo"
    assert body["admin_name"] == "Amir (Sarajevo shop)"
    assert body["admin_remarks"] == "Pays fast. Prefers WhatsApp."
    assert body["role"] == "admin"

    listed = {u["id"]: u for u in admin_api.get("/admin/users").json()}
    assert listed[uid]["admin_remarks"] == "Pays fast. Prefers WhatsApp."

    logs = asyncio.get_event_loop().run_until_complete(ActivityLog.find_all().to_list())
    assert len(logs) == 1 and logs[0].entity_id == uid
    assert set(logs[0].metadata["fields"]) == {
        "email", "whatsapp_phone", "country", "city", "admin_name", "admin_remarks", "role"}
    # Values (remarks, contact details) stay out of the log.
    assert "Pays fast" not in logs[0].description

    # Empty strings clear optional fields.
    r = admin_api.patch(f"/admin/users/{uid}", json={"admin_remarks": "  ", "city": ""})
    assert r.status_code == 200 and r.json()["admin_remarks"] is None and r.json()["city"] is None


def test_validation(admin_api, users_db):
    uid = str(users_db["dealer"].id)
    assert admin_api.patch(f"/admin/users/{uid}", json={"email": "not-an-email"}).status_code == 422
    assert admin_api.patch(f"/admin/users/{uid}", json={"email": None}).status_code == 422
    assert admin_api.patch(f"/admin/users/{uid}", json={"whatsapp_phone": "123"}).status_code == 422
    assert admin_api.patch(f"/admin/users/{uid}", json={"role": "collector"}).status_code == 422
    assert admin_api.patch(f"/admin/users/{uid}", json={"admin_remarks": "x" * 2001}).status_code == 422
    # Own role cannot be changed (no locking yourself out).
    me = str(users_db["admin"].id)
    assert admin_api.patch(f"/admin/users/{me}", json={"role": "dealer"}).status_code == 400
    # A legacy collector can be edited without touching the role.
    other = str(users_db["other"].id)
    r = admin_api.patch(f"/admin/users/{other}", json={"role": "collector", "city": "Mostar"})
    assert r.status_code == 200 and r.json()["role"] == "collector"


def test_conflicts_are_409(admin_api, users_db):
    uid = str(users_db["dealer"].id)
    # Email uniqueness ignores case.
    r = admin_api.patch(f"/admin/users/{uid}", json={"email": "taken@example.com"})
    assert r.status_code == 409
    r = admin_api.patch(f"/admin/users/{uid}", json={"whatsapp_phone": "+387 62 222 222"})
    assert r.status_code == 409
    # Re-saving the user's own values is not a conflict.
    r = admin_api.patch(f"/admin/users/{uid}", json={"email": "DEALER@example.com", "whatsapp_phone": "+38761111111"})
    assert r.status_code == 200, r.text


def test_non_admin_cannot_edit(dealer_api, users_db):
    uid = str(users_db["other"].id)
    assert dealer_api.patch(f"/admin/users/{uid}", json={"admin_remarks": "x"}).status_code == 403
    assert dealer_api.get("/admin/users").status_code == 403


def test_admin_fields_never_reach_user_responses(admin_api, dealer_api, users_db):
    uid = str(users_db["dealer"].id)
    admin_api.patch(f"/admin/users/{uid}", json={"admin_name": "Secret label", "admin_remarks": "Secret note"})

    me = dealer_api.get("/profile/me").json()
    public = dealer_api.get(f"/profile/user/{uid}").json()
    for payload in (me, public):
        assert "admin_name" not in payload and "admin_remarks" not in payload
        assert "Secret" not in str(payload)

    # A user cannot set them through their own profile either.
    dealer_api.patch("/profile/me", json={"admin_remarks": "self-set", "admin_name": "self"})
    after = admin_api.get("/admin/users").json()
    row = next(u for u in after if u["id"] == uid)
    assert row["admin_remarks"] == "Secret note" and row["admin_name"] == "Secret label"


def test_admin_fields_only_referenced_by_admin_code():
    """Guard: any new serializer that mentions the admin-only fields must be an admin one."""
    app_dir = Path(__file__).resolve().parents[1] / "app"
    allowed = {app_dir / "models" / "user.py", app_dir / "api" / "v1" / "endpoints" / "admin.py"}
    offenders = [
        str(p.relative_to(app_dir)) for p in app_dir.rglob("*.py")
        if p not in allowed and re.search(r"admin_remarks|\.admin_name\b|[\"']admin_name[\"']", p.read_text())
    ]
    assert offenders == []
