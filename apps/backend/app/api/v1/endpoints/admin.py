import re
from typing import Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from datetime import datetime
import secrets
import string
import logging
import httpx

from app.core.deps import get_current_admin_user
from app.core.security import get_password_hash
from app.models.user import User, UserRole, AuthProvider
from app.models.watch import Watch
from app.services.email import email_service
from app.services.storage import create_thumbnail, upload_image

router = APIRouter()


# Response models
class UserListResponse(BaseModel):
    id: str
    email: str
    name: str
    role: UserRole
    verified: bool
    approved: bool
    is_active: bool
    created_at: datetime
    auth_provider: AuthProvider = AuthProvider.EMAIL
    average_rating: float = 0.0
    review_count: int = 0
    whatsapp_phone: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    # Admin-only fields: only ever returned by these /admin endpoints.
    admin_name: Optional[str] = None
    admin_remarks: Optional[str] = None

    class Config:
        from_attributes = True


def _admin_user_payload(user: User) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "verified": user.verified,
        "approved": user.approved,
        "is_active": user.is_active,
        "created_at": user.created_at,
        "auth_provider": user.auth_provider,
        "average_rating": user.average_rating,
        "review_count": user.review_count,
        "whatsapp_phone": user.whatsapp_phone,
        "country": user.country,
        "city": user.city,
        "admin_name": user.admin_name,
        "admin_remarks": user.admin_remarks,
    }


class DashboardStats(BaseModel):
    total_users: int
    total_dealers: int
    total_collectors: int
    total_admins: int
    verified_users: int
    active_users: int
    pending_approval: int


@router.get("/dashboard", response_model=DashboardStats)
async def get_dashboard_stats(
    current_admin: User = Depends(get_current_admin_user)
) -> Any:
    """Get dashboard statistics (Admin only)"""

    # Use count queries instead of loading all users into memory
    stats = {
        "total_users": await User.find().count(),
        "total_dealers": await User.find(User.role == UserRole.DEALER).count(),
        "total_collectors": await User.find(User.role == UserRole.COLLECTOR).count(),
        "total_admins": await User.find(User.role == UserRole.ADMIN).count(),
        "verified_users": await User.find(User.verified == True).count(),
        "active_users": await User.find(User.is_active == True).count(),
        "pending_approval": await User.find(
            User.approved == False, User.role != UserRole.ADMIN
        ).count(),
    }

    return stats


@router.get("/users", response_model=List[UserListResponse])
async def list_users(
    current_admin: User = Depends(get_current_admin_user),
    skip: int = 0,
    limit: int = 100,
) -> Any:
    """List all users (Admin only)"""

    users = await User.find_all().skip(skip).limit(limit).to_list()

    return [_admin_user_payload(user) for user in users]


# Declared before /users/{user_id}: FastAPI matches routes in order, so otherwise
# "pending" would be read as a user id.
@router.get("/users/pending", response_model=List[UserListResponse])
async def list_pending_users(
    current_admin: User = Depends(get_current_admin_user),
    skip: int = 0,
    limit: int = 100,
) -> Any:
    """List all users pending approval (Admin only)"""

    # Find users who are not approved and not admins
    users = await User.find(
        User.approved == False,
        User.role != UserRole.ADMIN
    ).skip(skip).limit(limit).to_list()

    return [_admin_user_payload(user) for user in users]


@router.get("/users/{user_id}", response_model=UserListResponse)
async def get_user(
    user_id: str,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Get user by ID (Admin only)"""
    from beanie import PydanticObjectId

    user = await User.get(PydanticObjectId(user_id))

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    return _admin_user_payload(user)


class UserUpdate(BaseModel):
    verified: bool | None = None
    approved: bool | None = None
    is_active: bool | None = None
    role: UserRole | None = None
    # Admin edit dialog. Sending "" (or null) for an optional text field clears it.
    email: EmailStr | None = None
    whatsapp_phone: str | None = Field(None, max_length=40)
    country: str | None = Field(None, max_length=80)
    city: str | None = Field(None, max_length=80)
    admin_name: str | None = Field(None, max_length=120)
    admin_remarks: str | None = Field(None, max_length=2000)


# Roles an admin can assign from the edit dialog (collector is legacy: kept as-is
# until changed, but no longer handed out).
ASSIGNABLE_ROLES = {UserRole.ADMIN, UserRole.DEALER}
_TEXT_FIELDS = ("country", "city", "admin_name", "admin_remarks")


def _clean(value: Optional[str]) -> Optional[str]:
    value = (value or "").strip()
    return value or None


@router.patch("/users/{user_id}", response_model=UserListResponse)
async def update_user(
    user_id: str,
    user_update: UserUpdate,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Update user (Admin only)"""
    from beanie import PydanticObjectId

    user = await User.get(PydanticObjectId(user_id))

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    sent = user_update.model_dump(exclude_unset=True)
    changed: list[str] = []

    if "email" in sent:
        if user_update.email is None:
            raise HTTPException(status_code=422, detail="Email cannot be empty")
        email = str(user_update.email).strip()
        if email.lower() != (user.email or "").lower():
            clash = await User.find_one(
                {"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}, "_id": {"$ne": user.id}}
            )
            if clash:
                raise HTTPException(status_code=409, detail="A user with this email already exists")
        if email != user.email:
            user.email = email
            changed.append("email")

    if "whatsapp_phone" in sent:
        raw = _clean(user_update.whatsapp_phone)
        phone = None
        if raw:
            from app.services.phone import normalize_phone

            phone = normalize_phone(raw)
            if not phone:
                raise HTTPException(
                    status_code=422,
                    detail="Enter a valid phone number including the country code",
                )
            clash = await User.find_one(User.whatsapp_phone == phone, User.id != user.id)
            if clash:
                raise HTTPException(status_code=409, detail="A user with this phone number already exists")
        if phone != user.whatsapp_phone:
            user.whatsapp_phone = phone
            changed.append("whatsapp_phone")

    for field in _TEXT_FIELDS:
        if field in sent:
            value = _clean(sent[field])
            if value != getattr(user, field):
                setattr(user, field, value)
                changed.append(field)

    if user_update.role is not None and user_update.role != user.role:
        if user_update.role not in ASSIGNABLE_ROLES:
            raise HTTPException(status_code=422, detail="Role must be admin or dealer")
        if str(user.id) == str(current_admin.id):
            raise HTTPException(status_code=400, detail="You cannot change your own role")
        changed.append("role")

    # Update fields if provided
    if user_update.verified is not None:
        user.verified = user_update.verified
    newly_approved = bool(user_update.approved) and not user.approved
    if user_update.approved is not None:
        user.approved = user_update.approved
    if user_update.is_active is not None:
        user.is_active = user_update.is_active
    if user_update.role is not None:
        user.role = user_update.role

    user.updated_at = datetime.utcnow()
    await user.save()

    if changed:
        from app.api.v1.endpoints.activity import log_activity
        from app.models.activity_log import ActivityType, EntityType

        # Field names only: remarks and contact details stay out of the log.
        await log_activity(
            ActivityType.ADMIN_ACTION,
            f"Admin edited user {user.email}: {', '.join(changed)}",
            user=current_admin,
            entity_type=EntityType.USER,
            entity_id=str(user.id),
            metadata={"fields": changed},
            platform="admin",
        )

    if newly_approved:
        from app.services.whatsapp_sender import notify_account_approved
        await notify_account_approved(user)

    return _admin_user_payload(user)


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: str,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Delete user (Admin only)"""
    from beanie import PydanticObjectId
    from app.models.billing import Subscription, SubscriptionHistory

    user = await User.get(PydanticObjectId(user_id))

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    # Prevent deleting yourself
    if str(user.id) == str(current_admin.id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete your own account"
        )

    # Cancel and delete user's subscription if exists
    subscription = await Subscription.find_one(Subscription.user_id == user_id)
    if subscription:
        # Delete subscription history records
        await SubscriptionHistory.find(
            SubscriptionHistory.subscription_id == str(subscription.id)
        ).delete()
        # Delete the subscription
        await subscription.delete()

    await user.delete()

    return {"message": "User deleted successfully"}


@router.post("/users/{user_id}/approve")
async def approve_user(
    user_id: str,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Approve a user account (Admin only)"""
    from beanie import PydanticObjectId

    user = await User.get(PydanticObjectId(user_id))

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    if user.approved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User is already approved"
        )

    user.approved = True
    user.updated_at = datetime.utcnow()
    await user.save()

    # Redesign v3 §10.2: the user hears about the approval on WhatsApp (email fallback
    # when no WhatsApp provider is configured or the send fails).
    from app.services.whatsapp_sender import notify_account_approved
    channel = await notify_account_approved(user)

    return {
        "message": "User approved successfully",
        "notified_via": channel,
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
            "approved": user.approved,
        }
    }


@router.post("/users/approve-all")
async def approve_all_users(
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Approve all pending user accounts (Admin only)"""
    pending_users = await User.find(
        User.approved == False, User.role != UserRole.ADMIN
    ).to_list()

    from app.services.whatsapp_sender import notify_account_approved

    count = 0
    for user in pending_users:
        user.approved = True
        user.updated_at = datetime.utcnow()
        await user.save()
        await notify_account_approved(user)
        count += 1

    return {"message": f"Approved {count} users"}


@router.post("/users/{user_id}/reject")
async def reject_user(
    user_id: str,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Reject a user account (Admin only)"""
    from beanie import PydanticObjectId

    user = await User.get(PydanticObjectId(user_id))

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    # Deactivate the user
    user.approved = False
    user.is_active = False
    user.updated_at = datetime.utcnow()
    await user.save()

    return {
        "message": "User rejected successfully",
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
            "approved": user.approved,
            "is_active": user.is_active,
        }
    }


class AdminInviteRequest(BaseModel):
    email: EmailStr
    name: str


def generate_temp_password(length: int = 12) -> str:
    """Generate a secure temporary password"""
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(length))


@router.post("/invite-admin")
async def invite_admin(
    request: AdminInviteRequest,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Invite a new admin user (Admin only)"""

    # Check if user already exists
    existing_user = await User.find_one(User.email == request.email)
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email already exists"
        )

    # Generate temporary password
    temp_password = generate_temp_password()

    # Create admin user
    user = User(
        email=request.email,
        hashed_password=get_password_hash(temp_password),
        name=request.name,
        role=UserRole.ADMIN,
        verified=True,  # Auto-verify admin invites
        approved=True,  # Auto-approve admin invites
        is_active=True,
    )
    await user.insert()

    # Send admin invite email
    await email_service.send_admin_invite_email(
        to_email=request.email,
        inviter_name=current_admin.name,
        temp_password=temp_password
    )

    return {
        "message": "Admin invitation sent successfully",
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
            "role": user.role.value,
        }
    }


class AdminReinviteRequest(BaseModel):
    email: EmailStr


@router.post("/reinvite-admin")
async def reinvite_admin(
    request: AdminReinviteRequest,
    current_admin: User = Depends(get_current_admin_user),
) -> Any:
    """Re-invite an existing admin user with a new password (Admin only)"""

    # Find the admin user
    user = await User.find_one(User.email == request.email)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    if user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User is not an admin"
        )

    # Generate new temporary password
    temp_password = generate_temp_password()

    # Update user password
    user.hashed_password = get_password_hash(temp_password)
    user.updated_at = datetime.utcnow()
    await user.save()

    # Send admin invite email with new credentials
    await email_service.send_admin_invite_email(
        to_email=user.email,
        inviter_name=current_admin.name,
        temp_password=temp_password
    )

    return {
        "message": "Re-invitation sent successfully",
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
        }
    }


@router.post("/watches/generate-thumbnails")
async def generate_missing_thumbnails(
    current_admin: User = Depends(get_current_admin_user)
) -> Any:
    """Generate thumbnails for watches that have a cover_image but no cover_image_thumbnail."""
    watches = await Watch.find(
        {"cover_image": {"$ne": None, "$ne": ""}},
        {"$or": [
            {"cover_image_thumbnail": None},
            {"cover_image_thumbnail": ""},
        ]},
    ).to_list()

    processed = 0
    failed = 0

    async with httpx.AsyncClient(timeout=30.0) as client:
        for watch in watches:
            try:
                # Download the full-size image
                response = await client.get(watch.cover_image)
                if response.status_code != 200:
                    failed += 1
                    continue

                image_data = response.content

                # Upload with thumbnail generation
                watch_id = str(watch.id)
                result = await upload_image(
                    image_data,
                    folder="watches",
                    filename=f"watch_{watch_id}_thumb",
                    optimize=False,
                    create_thumb=True,
                )

                if result.get("thumbnail_url"):
                    watch.cover_image_thumbnail = result["thumbnail_url"]
                    await watch.save()
                    processed += 1
                else:
                    failed += 1
            except Exception as e:
                logging.error(f"Failed to generate thumbnail for watch {watch.id}: {e}")
                failed += 1

    return {
        "message": f"Thumbnail generation complete",
        "total_missing": len(watches),
        "processed": processed,
        "failed": failed,
    }
