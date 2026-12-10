import os
import json
import secrets
from datetime import datetime, timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.database.indexes import paginate_query
from app.core.config import settings
from app.core.security import hash_password, verify_password
from app.core.rate_limiter import rate_limit
from app.models.platform_user import (
    PlatformUser,
    PLATFORM_OWNER_ROLE,
    PLATFORM_DEVELOPER_ROLE,
    PLATFORM_PERMISSION_CATALOG,
    VALID_PLATFORM_ROLES,
    validate_developer_permissions,
)
from app.models.platform_session import PlatformSession
from app.models.platform_invitation import PlatformInvitation
from app.models.audit_log import AuditLog
from app.models.company import Company
from app.models.user import User
from app.models.user_session import UserSession
from app.models.worker import Worker
from app.api.deps import (
    require_any_platform_permission,
    require_platform_owner,
    require_platform_permission,
)
from app.services.email_service import EmailService
from app.services.access_control_service import access_control_service
from app.schemas.platform import (
    CompanyApproveRequest,
    CompanyStatusActionRequest,
    PlatformInvitationCreateRequest,
    PlatformInvitationResponse,
    PlatformInvitationAcceptRequest,
    PlatformUserResponse,
    PlatformUserUpdateRequest,
)

router = APIRouter()


def _to_inv_resp(inv: PlatformInvitation, raw_token: str | None = None) -> PlatformInvitationResponse:
    try:
        perms = json.loads(inv.permissions_json or "[]")
    except Exception:
        perms = []
    return PlatformInvitationResponse(
        id=inv.id,
        email=inv.email,
        full_name=inv.full_name,
        role=inv.role,
        permissions=perms,
        status=inv.status,
        expires_at=inv.expires_at,
        accepted_at=inv.accepted_at,
        created_at=inv.created_at,
        dev_invite_token=raw_token,
    )


def _to_user_resp(u: PlatformUser) -> PlatformUserResponse:
    return PlatformUserResponse(
        id=u.id,
        email=u.email,
        full_name=u.full_name,
        role=u.role,
        permissions=u.get_permissions(),
        is_active=u.is_active,
        is_locked=u.is_locked,
        lock_reason=u.lock_reason,
        last_login_at=u.last_login_at,
        last_login_ip=u.last_login_ip,
        created_at=u.created_at,
    )


@router.post("/invitations", response_model=PlatformInvitationResponse, status_code=status.HTTP_201_CREATED, summary="Invite Platform User (PLATFORM_OWNER Only)")
def create_platform_invitation(
    req: PlatformInvitationCreateRequest,
    request: Request,
    owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    """Only PLATFORM_OWNER can invite additional PLATFORM_DEVELOPER or PLATFORM_OWNER users."""
    target_role = req.role.strip().upper()
    if target_role not in VALID_PLATFORM_ROLES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Role must be PLATFORM_OWNER or PLATFORM_DEVELOPER.")

    clean_email = req.email.strip().lower()
    if db.query(PlatformUser).filter(PlatformUser.email.ilike(clean_email)).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A platform account with this email already exists.")

    raw_token = secrets.token_urlsafe(32)
    if target_role == PLATFORM_OWNER_ROLE:
        perms = ["*"]
    else:
        try:
            perms = validate_developer_permissions(req.permissions or [])
        except ValueError as ve:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    inv = PlatformInvitation(
        invited_by_id=owner.id,
        email=clean_email,
        full_name=req.full_name.strip(),
        role=target_role,
        permissions_json=json.dumps(perms),
        token_hash=PlatformInvitation.hash_token(raw_token),
        status="Pending",
        expires_at=datetime.utcnow() + timedelta(hours=req.expires_in_hours),
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)

    EmailService.send_invitation_email(
        to_email=clean_email,
        recipient_name=inv.full_name,
        company_name="BandhSetu Platform",
        role=target_role,
        invite_token=raw_token,
        expires_hours=req.expires_in_hours,
    )

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="PLATFORM_INVITATION_CREATED",
        user_email=owner.email,
        user_role=owner.role,
        ip_address=client_ip,
        details=f"Owner {owner.email} invited {clean_email} as {target_role}.",
        business_id=0,
    )

    is_dev = settings.DEBUG or os.getenv("TESTING") == "1"
    return _to_inv_resp(inv, raw_token=raw_token if is_dev else None)


@router.get("/invitations", response_model=List[PlatformInvitationResponse], summary="List Platform Invitations (PLATFORM_OWNER Only)")
def list_platform_invitations(
    owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    invs = db.query(PlatformInvitation).order_by(PlatformInvitation.id.desc()).all()
    changed = False
    for inv in invs:
        if inv.status == "Pending" and inv.is_expired():
            inv.status = "Expired"
            changed = True
    if changed:
        db.commit()
    return [_to_inv_resp(i) for i in invs]


@router.post("/invitations/{invite_id}/revoke", response_model=PlatformInvitationResponse, summary="Revoke Platform Invitation (PLATFORM_OWNER Only)")
def revoke_platform_invitation(
    invite_id: int,
    request: Request,
    owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    inv = db.query(PlatformInvitation).filter(PlatformInvitation.id == invite_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Platform invitation not found.")
    if inv.status != "Pending":
        raise HTTPException(status_code=400, detail=f"Invitation is already {inv.status}.")

    inv.status = "Revoked"
    db.commit()
    db.refresh(inv)

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="PLATFORM_INVITATION_REVOKED",
        user_email=owner.email,
        user_role=owner.role,
        ip_address=client_ip,
        details=f"Revoked platform invitation #{inv.id} ({inv.email}).",
        business_id=0,
    )
    return _to_inv_resp(inv)


@router.get("/invitations/verify/{token}", summary="Verify Platform Invitation Token")
def verify_platform_invitation(token: str, db: Session = Depends(get_db)):
    inv = db.query(PlatformInvitation).filter(
        PlatformInvitation.token_hash == PlatformInvitation.hash_token(token)
    ).first()
    if not inv or inv.status != "Pending":
        raise HTTPException(status_code=400, detail="Platform invitation is invalid or already used/revoked.")
    if inv.is_expired():
        inv.status = "Expired"
        db.commit()
        raise HTTPException(status_code=400, detail="Platform invitation has expired.")
    return {
        "valid": True,
        "full_name": inv.full_name,
        "role": inv.role,
        "masked_email": EmailService.mask_email(inv.email),
        "expires_at": inv.expires_at,
    }


@router.post("/invitations/accept", response_model=PlatformUserResponse, status_code=status.HTTP_201_CREATED, summary="Accept Platform Invitation")
def accept_platform_invitation(
    req: PlatformInvitationAcceptRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """Accepts a single-use expiring platform invitation. Account must still complete MFA login."""
    inv = db.query(PlatformInvitation).filter(
        PlatformInvitation.token_hash == PlatformInvitation.hash_token(req.token)
    ).first()
    if not inv or inv.status != "Pending":
        raise HTTPException(status_code=400, detail="Platform invitation is invalid, revoked, or already used.")
    if inv.is_expired():
        inv.status = "Expired"
        db.commit()
        raise HTTPException(status_code=400, detail="Platform invitation has expired.")
    if db.query(PlatformUser).filter(PlatformUser.email.ilike(inv.email)).first():
        raise HTTPException(status_code=400, detail="A platform account with this email already exists.")

    new_user = PlatformUser(
        email=inv.email,
        full_name=inv.full_name,
        hashed_password=hash_password(req.password.strip()),
        role=inv.role,
        permissions_json=inv.permissions_json,
        is_active=True,
        is_locked=False,
        is_email_verified=False,
        token_version=1,
        created_by_id=inv.invited_by_id,
    )
    db.add(new_user)
    inv.status = "Accepted"
    inv.accepted_at = datetime.utcnow()
    db.commit()
    db.refresh(new_user)

    from app.services.email_verification_service import EmailVerificationService
    EmailVerificationService.issue_and_send_verification(
        db,
        user_type="platform",
        user_id=new_user.id,
        email=new_user.email,
        full_name=new_user.full_name,
    )

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="PLATFORM_INVITATION_ACCEPTED",
        user_email=new_user.email,
        user_role=new_user.role,
        ip_address=client_ip,
        details=f"Platform invitation #{inv.id} accepted for role {new_user.role}.",
        business_id=0,
    )
    return _to_user_resp(new_user)


@router.get("/permissions/catalog", summary="Get Supported Platform Developer Permissions Catalog")
def get_platform_permission_catalog(
    _plat_user: PlatformUser = Depends(require_any_platform_permission("platform_users:read", "platform_permissions:manage")),
):
    return PLATFORM_PERMISSION_CATALOG


@router.get("/users", response_model=List[PlatformUserResponse], summary="List Platform Users (Owner or platform_users:read)")
def list_platform_users(
    _plat_user: PlatformUser = Depends(require_any_platform_permission("platform_users:read", "platform_users:manage", "platform_permissions:manage")),
    db: Session = Depends(get_db),
):
    users = db.query(PlatformUser).order_by(PlatformUser.id.asc()).all()
    return [_to_user_resp(u) for u in users]


@router.patch(
    "/users/{user_id}",
    response_model=PlatformUserResponse,
    summary="Update Platform User Role, Permissions or Status",
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60))],
)
def update_platform_user(
    user_id: int,
    req: PlatformUserUpdateRequest,
    request: Request,
    actor: PlatformUser = Depends(require_any_platform_permission("platform_users:manage", "platform_permissions:manage")),
    db: Session = Depends(get_db),
):
    target = db.query(PlatformUser).filter(PlatformUser.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Platform user not found.")

    # Permission boundary checks for developers with partial permissions
    if (req.role is not None or req.permissions is not None) and not actor.has_permission("platform_permissions:manage"):
        raise HTTPException(status_code=403, detail="Missing 'platform_permissions:manage' permission.")
    if (req.is_active is not None or req.is_locked is not None) and not actor.has_permission("platform_users:manage"):
        raise HTTPException(status_code=403, detail="Missing 'platform_users:manage' permission.")

    # Only PLATFORM_OWNER may change roles or touch an Owner account
    if (req.role is not None or target.role == PLATFORM_OWNER_ROLE) and actor.role != PLATFORM_OWNER_ROLE:
        raise HTTPException(status_code=403, detail="Only PLATFORM_OWNER may modify roles or Owner accounts.")

    if target.id == actor.id and (
        (req.role is not None and req.role != PLATFORM_OWNER_ROLE)
        or req.is_active is False
        or req.is_locked is True
    ):
        raise HTTPException(status_code=400, detail="PLATFORM_OWNER cannot self-demote or self-suspend.")

    # Re-authentication required for role or permission changes
    if req.role is not None or req.permissions is not None:
        if not req.confirm_password or not verify_password(req.confirm_password, actor.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Recent password confirmation is required for role or permission changes.",
            )

    # Last-owner protection
    if target.role == PLATFORM_OWNER_ROLE and (
        (req.role is not None and req.role.strip().upper() != PLATFORM_OWNER_ROLE)
        or req.is_active is False
        or req.is_locked is True
    ):
        other_active_owners = (
            db.query(PlatformUser)
            .filter(
                PlatformUser.id != target.id,
                PlatformUser.role == PLATFORM_OWNER_ROLE,
                PlatformUser.is_active == True,
                PlatformUser.is_locked == False,
            )
            .count()
        )
        if other_active_owners == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot demote or suspend the last active PLATFORM_OWNER.",
            )

    changes = []
    if req.role is not None:
        new_role = req.role.strip().upper()
        if new_role not in VALID_PLATFORM_ROLES:
            raise HTTPException(status_code=400, detail="Invalid platform role.")
        if target.role != new_role:
            changes.append(f"role: {target.role}->{new_role}")
            target.role = new_role

    if req.permissions is not None:
        if target.role == PLATFORM_OWNER_ROLE:
            target.set_permissions(["*"])
        else:
            try:
                validated_perms = validate_developer_permissions(req.permissions)
            except ValueError as ve:
                raise HTTPException(status_code=400, detail=str(ve))
            target.set_permissions(validated_perms)
        changes.append("permissions_updated")

    if req.is_active is not None and target.is_active != req.is_active:
        target.is_active = req.is_active
        changes.append(f"is_active->{req.is_active}")

    if req.is_locked is not None and target.is_locked != req.is_locked:
        target.is_locked = req.is_locked
        target.lock_reason = req.lock_reason
        changes.append(f"is_locked->{req.is_locked}")

    if changes:
        target.token_version += 1
        db.query(PlatformSession).filter(
            PlatformSession.platform_user_id == target.id,
            PlatformSession.is_active == True,
        ).update({
            PlatformSession.is_active: False,
            PlatformSession.revoked_at: datetime.utcnow(),
            PlatformSession.revoke_reason: "ADMIN_UPDATED_ACCOUNT",
        })

    db.commit()
    db.refresh(target)

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="PLATFORM_USER_UPDATED",
        user_email=actor.email,
        user_role=actor.role,
        ip_address=client_ip,
        details=f"{actor.email} updated platform user {target.email}: {', '.join(changes) or 'no-op'}.",
        business_id=0,
    )
    return _to_user_resp(target)


@router.get("/users/{user_id}/sessions", summary="List Platform User Sessions")
def list_platform_user_sessions(
    user_id: int,
    _plat_user: PlatformUser = Depends(require_any_platform_permission("platform_users:read", "platform_sessions:revoke")),
    db: Session = Depends(get_db),
):
    sessions = (
        db.query(PlatformSession)
        .filter(PlatformSession.platform_user_id == user_id)
        .order_by(PlatformSession.created_at.desc())
        .limit(30)
        .all()
    )
    return [
        {
            "session_id": s.session_id,
            "ip_address": s.ip_address,
            "device_label": s.device_label,
            "is_active": s.is_active,
            "revoke_reason": s.revoke_reason,
            "created_at": s.created_at,
            "last_activity_at": s.last_activity_at,
            "expires_at": s.expires_at,
        }
        for s in sessions
    ]


@router.post(
    "/sessions/{session_id}/revoke",
    summary="Revoke a Platform Session",
    dependencies=[Depends(rate_limit(max_requests=30, window_seconds=60))],
)
def revoke_platform_session(
    session_id: str,
    request: Request,
    actor: PlatformUser = Depends(require_any_platform_permission("platform_sessions:revoke", "platform_users:manage")),
    db: Session = Depends(get_db),
):
    sess = db.query(PlatformSession).filter(PlatformSession.session_id == session_id).first()
    if not sess:
        raise HTTPException(status_code=404, detail="Platform session not found.")
    target_user = db.query(PlatformUser).filter(PlatformUser.id == sess.platform_user_id).first()
    if target_user and target_user.role == PLATFORM_OWNER_ROLE and actor.role != PLATFORM_OWNER_ROLE:
        raise HTTPException(status_code=403, detail="Only PLATFORM_OWNER may revoke an Owner session.")

    sess.is_active = False
    sess.revoked_at = datetime.utcnow()
    sess.revoke_reason = "REVOKED_BY_ADMIN"
    if target_user:
        target_user.token_version += 1
    db.commit()

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="PLATFORM_SESSION_REVOKED",
        user_email=actor.email,
        user_role=actor.role,
        ip_address=client_ip,
        details=f"Revoked platform session {session_id} for {target_user.email if target_user else sess.platform_user_id}.",
        business_id=0,
    )
    return {"message": "Platform session revoked.", "session_id": session_id}


@router.delete("/users/{user_id}", summary="Delete Platform User (PLATFORM_OWNER Only)")
def delete_platform_user(
    user_id: int,
    request: Request,
    owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    if user_id == owner.id:
        raise HTTPException(status_code=400, detail="PLATFORM_OWNER cannot delete their own account.")
    target = db.query(PlatformUser).filter(PlatformUser.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Platform user not found.")

    if target.role == PLATFORM_OWNER_ROLE:
        other_owners = (
            db.query(PlatformUser)
            .filter(
                PlatformUser.id != target.id,
                PlatformUser.role == PLATFORM_OWNER_ROLE,
                PlatformUser.is_active == True,
                PlatformUser.is_locked == False,
            )
            .count()
        )
        if other_owners == 0:
            raise HTTPException(status_code=400, detail="Cannot delete the last active PLATFORM_OWNER.")

    target_email = target.email
    db.delete(target)
    db.commit()

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="PLATFORM_USER_DELETED",
        user_email=owner.email,
        user_role=owner.role,
        ip_address=client_ip,
        details=f"Owner {owner.email} deleted platform user {target_email}.",
        business_id=0,
    )
    return {"message": f"Platform user {target_email} deleted."}


@router.get("/audit-logs", summary="View & Search System-Level Platform Audit Logs")
def get_platform_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    page: Optional[int] = Query(None, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    actor: Optional[str] = None,
    action: Optional[str] = None,
    target: Optional[str] = None,
    result: Optional[str] = Query(None, pattern="^(Success|Blocked)$"),
    audit_ref: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    _plat_user: PlatformUser = Depends(require_any_platform_permission("audit:read", "logs:read")),
    db: Session = Depends(get_db),
):
    """Returns immutable system/platform audit logs (business_id=0) with search, filtering, and pagination."""
    q = db.query(AuditLog).filter(AuditLog.business_id == 0)
    if actor:
        q = q.filter(AuditLog.user_email.ilike(f"%{actor.strip()}%"))
    if action:
        q = q.filter(AuditLog.action.ilike(f"%{action.strip()}%"))
    if target:
        q = q.filter(AuditLog.details.ilike(f"%{target.strip()}%"))
    if audit_ref:
        ref_digits = audit_ref.strip().upper().replace("AUD-", "")
        if ref_digits.isdigit():
            q = q.filter(AuditLog.id == int(ref_digits))
    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from.strip())
            q = q.filter(AuditLog.created_at >= dt_from)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_from ISO format.")
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to.strip())
            q = q.filter(AuditLog.created_at <= dt_to)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_to ISO format.")

    q = q.order_by(AuditLog.id.desc())

    def _serialize(l: AuditLog) -> dict:
        res_label = "Blocked" if "FAILED" in l.action or "LOCKED" in l.action or "BLOCKED" in l.action else "Success"
        return {
            "id": l.id,
            "audit_ref": f"AUD-{l.id:05d}",
            "actor": l.user_email or "System",
            "actor_role": l.user_role or "SYSTEM",
            "action": l.action,
            "target": l.details or "-",
            "result": res_label,
            "ip_address": l.ip_address,
            "timestamp_ist": l.timestamp_ist,
        }

    if page is None and not result:
        logs = q.limit(limit).all()
        return [_serialize(l) for l in logs]

    if result:
        all_rows = [_serialize(l) for l in q.all()]
        filtered = [r for r in all_rows if r["result"] == result]
        p = page or 1
        total = len(filtered)
        total_pages = (total + page_size - 1) // page_size if total > 0 else 1
        start = (p - 1) * page_size
        return {
            "items": filtered[start : start + page_size],
            "total": total,
            "page": p,
            "page_size": page_size,
            "total_pages": total_pages,
            "has_next": p < total_pages,
            "has_prev": p > 1,
        }

    pg = paginate_query(q, page=page or 1, page_size=page_size, max_page_size=100)
    pg["items"] = [_serialize(l) for l in pg["items"]]
    return pg


@router.get("/companies/metadata", summary="View Company Metadata Only (companies:metadata)")
def get_companies_metadata(
    _plat_user: PlatformUser = Depends(require_platform_permission("companies:metadata")),
    db: Session = Depends(get_db),
):
    """Returns non-sensitive company status metadata and aggregated user counts only (no artisan PII or financial ledgers)."""
    user_counts = dict(
        db.query(User.business_id, func.count(User.id))
        .group_by(User.business_id)
        .all()
    )
    comps = db.query(Company).order_by(Company.id.asc()).all()
    return [
        {
            "id": c.id,
            "code": c.code,
            "name": c.name,
            "status": c.status,
            "is_deleted": c.is_deleted,
            "registered_users": int(user_counts.get(c.id, 0)),
            "created_at": c.created_at,
        }
        for c in comps
    ]


def _serialize_company_directory_entries(
    db: Session,
    companies: list[Company],
    is_owner: bool,
) -> list[dict]:
    """Serialize non-operational company metadata with strict role-based isolation."""
    comp_ids = [c.id for c in companies]
    user_stats = {}
    manager_counts = {}
    artisan_counts = {}
    if comp_ids:
        rows = (
            db.query(User.business_id, func.count(User.id), func.max(User.last_login_at))
            .filter(User.business_id.in_(comp_ids))
            .group_by(User.business_id)
            .all()
        )
        for bid, cnt, last_act in rows:
            user_stats[bid] = (int(cnt), last_act)

        mgr_rows = (
            db.query(User.business_id, func.count(User.id))
            .filter(User.business_id.in_(comp_ids), User.role == "manager")
            .group_by(User.business_id)
            .all()
        )
        for bid, cnt in mgr_rows:
            manager_counts[bid] = int(cnt)

        art_rows = (
            db.query(Worker.business_id, func.count(Worker.id))
            .filter(Worker.business_id.in_(comp_ids))
            .group_by(Worker.business_id)
            .all()
        )
        for bid, cnt in art_rows:
            artisan_counts[bid] = int(cnt)

    owners_map = {}
    if is_owner and companies:
        owner_ids = [c.owner_admin_id for c in companies if c.owner_admin_id]
        if owner_ids:
            for u in db.query(User).filter(User.id.in_(owner_ids)).all():
                owners_map[u.id] = u

    items_out = []
    for c in companies:
        entry = {
            "id": c.id,
            "code": c.code,
            "name": c.name,
            "status": c.status,
            "manager_count": manager_counts.get(c.id, 0),
            "artisan_count": artisan_counts.get(c.id, 0),
            "registered_users": user_stats.get(c.id, (0, None))[0],
            "suspension_reason": c.suspension_reason,
            "rejection_reason": c.rejection_reason,
            "reviewed_at": c.reviewed_at,
            "created_at": c.created_at,
        }
        # Only PLATFORM_OWNER receives owner contact metadata; Developers never see personal details
        if is_owner:
            entry["city"] = c.city
            entry["state"] = c.state
            entry["owner_name"] = owners_map[c.owner_admin_id].full_name if c.owner_admin_id in owners_map else None
            entry["owner_email"] = owners_map[c.owner_admin_id].email if c.owner_admin_id in owners_map else c.email
            entry["last_activity_at"] = user_stats.get(c.id, (0, None))[1]
        items_out.append(entry)
    return items_out


@router.get("/companies/directory", summary="Paginated & Searchable Company Directory (companies:metadata)")
def get_company_directory(
    search: Optional[str] = None,
    status_filter: Optional[str] = Query(
        None,
        alias="status",
        pattern="^(Active|ACTIVE|Suspended|SUSPENDED|PENDING_REVIEW|REJECTED)$",
    ),
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    _plat_user: PlatformUser = Depends(require_platform_permission("companies:metadata")),
    db: Session = Depends(get_db),
):
    """Returns paginated, non-sensitive company directory metadata with search, status/date filters, and owner info."""
    q = db.query(Company).filter(Company.is_deleted == False)
    if search:
        s = f"%{search.strip()}%"
        q = q.filter(Company.name.ilike(s) | Company.code.ilike(s) | Company.email.ilike(s))
    if status_filter:
        sf_up = status_filter.upper()
        if sf_up == "ACTIVE":
            q = q.filter(Company.status.in_(["Active", "ACTIVE"]))
        elif sf_up == "SUSPENDED":
            q = q.filter(Company.status.in_(["Suspended", "SUSPENDED"]))
        else:
            q = q.filter(Company.status == sf_up)
    if date_from:
        try:
            q = q.filter(Company.created_at >= datetime.fromisoformat(date_from.strip()))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_from ISO format.")
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to.strip())
            if len(date_to.strip()) == 10:
                dt_to = dt_to + timedelta(days=1)
            q = q.filter(Company.created_at <= dt_to)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_to ISO format.")

    q = q.order_by(Company.id.desc())

    pg = paginate_query(q, page=page, page_size=page_size, max_page_size=100)
    is_owner = _plat_user.role == PLATFORM_OWNER_ROLE
    pg["items"] = _serialize_company_directory_entries(db, pg["items"], is_owner=is_owner)
    return pg


@router.get("/companies/by-code/{company_code}", summary="Single Company Registration Review Metadata (companies:metadata)")
def get_company_by_code(
    company_code: str,
    _plat_user: PlatformUser = Depends(require_platform_permission("companies:metadata")),
    db: Session = Depends(get_db),
):
    """Fetch permitted registration review metadata for a single company by its code (e.g., COMP-0001)."""
    clean_code = (company_code or "").strip().upper()
    if not clean_code or len(clean_code) > 64:
        raise HTTPException(status_code=400, detail="Invalid company code.")
    company = (
        db.query(Company)
        .filter(func.upper(Company.code) == clean_code, Company.is_deleted == False)
        .first()
    )
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")
    is_owner = _plat_user.role == PLATFORM_OWNER_ROLE
    return _serialize_company_directory_entries(db, [company], is_owner=is_owner)[0]


def _revoke_company_sessions(db: Session, company_id: int, now_utc: datetime, reason_code: str) -> None:
    comp_user_ids = [uid for (uid,) in db.query(User.id).filter(User.business_id == company_id).all()]
    if comp_user_ids:
        db.query(UserSession).filter(
            UserSession.user_id.in_(comp_user_ids),
            UserSession.is_active == True,
        ).update(
            {
                UserSession.is_active: False,
                UserSession.revoked_at: now_utc,
                UserSession.revoke_reason: reason_code,
            },
            synchronize_session=False,
        )
        db.query(User).filter(User.id.in_(comp_user_ids)).update(
            {User.token_version: User.token_version + 1},
            synchronize_session=False,
        )


def _get_company_owner_email(db: Session, company: Company) -> Optional[str]:
    if company.owner_admin_id:
        u = db.query(User).filter(User.id == company.owner_admin_id).first()
        if u and u.email:
            return u.email
    return company.email


@router.post(
    "/companies/{company_id}/approve",
    summary="Approve Pending Company Registration (Owner or companies:approve)",
    dependencies=[Depends(rate_limit(max_requests=15, window_seconds=60))],
)
def approve_company(
    company_id: int,
    req: CompanyApproveRequest,
    request: Request,
    actor: PlatformUser = Depends(require_platform_permission("companies:approve")),
    db: Session = Depends(get_db),
):
    if not verify_password(req.confirm_password, actor.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password confirmation.")

    company = db.query(Company).filter(Company.id == company_id, Company.is_deleted == False).first()
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")
    if actor.role != PLATFORM_OWNER_ROLE and company.status != "PENDING_REVIEW":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform Developers may only approve PENDING_REVIEW company registrations.",
        )
    if company.status in ("Active", "ACTIVE"):
        raise HTTPException(status_code=409, detail="Company is already active.")

    now_utc = datetime.utcnow()
    company.status = "ACTIVE"
    company.reviewed_at = now_utc
    company.reviewed_by_id = actor.id
    company.rejection_reason = None
    company.suspension_reason = None
    company.suspended_at = None
    company.suspended_by_id = None

    client_ip = request.client.host if request.client else "unknown"
    note = (req.reason or f"Approved by {actor.role}").strip()
    access_control_service.log_audit(
        db=db,
        action="COMPANY_APPROVED",
        user_email=actor.email,
        user_role=actor.role,
        ip_address=client_ip,
        details=f"{actor.role} {actor.email} approved company {company.code} ({company.name}). Note: {note}",
        business_id=0,
    )
    db.commit()

    try:
        from app.services.notification_service import NotificationService
        NotificationService.notify_company_owner_status(
            company_name=company.name,
            company_code=company.code,
            owner_email=_get_company_owner_email(db, company),
            status_label="ACTIVE",
            reason=req.reason,
        )
    except Exception:
        pass

    return {"id": company.id, "code": company.code, "name": company.name, "status": company.status}


@router.post(
    "/companies/{company_id}/reject",
    summary="Reject Pending Company Registration (Owner or companies:approve)",
    dependencies=[Depends(rate_limit(max_requests=15, window_seconds=60))],
)
def reject_company(
    company_id: int,
    req: CompanyStatusActionRequest,
    request: Request,
    actor: PlatformUser = Depends(require_platform_permission("companies:approve")),
    db: Session = Depends(get_db),
):
    if not verify_password(req.confirm_password, actor.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password confirmation.")

    company = db.query(Company).filter(Company.id == company_id, Company.is_deleted == False).first()
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")
    if actor.role != PLATFORM_OWNER_ROLE and company.status != "PENDING_REVIEW":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform Developers may only reject PENDING_REVIEW company registrations.",
        )

    now_utc = datetime.utcnow()
    company.status = "REJECTED"
    company.rejection_reason = req.reason.strip()
    company.reviewed_at = now_utc
    company.reviewed_by_id = actor.id

    _revoke_company_sessions(db, company_id, now_utc, "COMPANY_REJECTED")

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="COMPANY_REJECTED",
        user_email=actor.email,
        user_role=actor.role,
        ip_address=client_ip,
        details=f"{actor.role} {actor.email} rejected company {company.code} ({company.name}). Reason: {company.rejection_reason}",
        business_id=0,
    )
    db.commit()

    try:
        from app.services.notification_service import NotificationService
        NotificationService.notify_company_owner_status(
            company_name=company.name,
            company_code=company.code,
            owner_email=_get_company_owner_email(db, company),
            status_label="REJECTED",
            reason=company.rejection_reason,
        )
    except Exception:
        pass

    return {"id": company.id, "code": company.code, "name": company.name, "status": company.status, "rejection_reason": company.rejection_reason}


@router.post(
    "/companies/{company_id}/suspend",
    summary="Suspend Company & Revoke Existing Sessions (PLATFORM_OWNER Only)",
    dependencies=[Depends(rate_limit(max_requests=15, window_seconds=60))],
)
def suspend_company(
    company_id: int,
    req: CompanyStatusActionRequest,
    request: Request,
    owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    if not verify_password(req.confirm_password, owner.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password confirmation for company suspension.",
        )

    company = db.query(Company).filter(Company.id == company_id, Company.is_deleted == False).first()
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")
    if company.status in ("Suspended", "SUSPENDED"):
        raise HTTPException(status_code=409, detail="Company is already suspended.")

    now_utc = datetime.utcnow()
    company.status = "SUSPENDED"
    company.suspension_reason = req.reason.strip()
    company.suspended_at = now_utc
    company.suspended_by_id = owner.id

    _revoke_company_sessions(db, company_id, now_utc, "COMPANY_SUSPENDED")

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="COMPANY_SUSPENDED",
        user_email=owner.email,
        user_role=owner.role,
        ip_address=client_ip,
        details=f"Owner {owner.email} suspended company {company.code} ({company.name}). Reason: {company.suspension_reason}",
        business_id=0,
    )
    db.commit()

    try:
        from app.services.notification_service import NotificationService
        NotificationService.notify_company_owner_status(
            company_name=company.name,
            company_code=company.code,
            owner_email=_get_company_owner_email(db, company),
            status_label="SUSPENDED",
            reason=company.suspension_reason,
        )
    except Exception:
        pass

    return {
        "id": company.id,
        "code": company.code,
        "name": company.name,
        "status": company.status,
        "suspension_reason": company.suspension_reason,
    }


@router.post(
    "/companies/{company_id}/reactivate",
    summary="Reactivate Suspended Company (PLATFORM_OWNER Only)",
    dependencies=[Depends(rate_limit(max_requests=15, window_seconds=60))],
)
def reactivate_company(
    company_id: int,
    req: CompanyStatusActionRequest,
    request: Request,
    owner: PlatformUser = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    if not verify_password(req.confirm_password, owner.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password confirmation for company reactivation.",
        )

    company = db.query(Company).filter(Company.id == company_id, Company.is_deleted == False).first()
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")
    if company.status in ("Active", "ACTIVE"):
        raise HTTPException(status_code=409, detail="Company is already active.")

    company.status = "ACTIVE"
    company.suspension_reason = None
    company.suspended_at = None
    company.suspended_by_id = None

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="COMPANY_REACTIVATED",
        user_email=owner.email,
        user_role=owner.role,
        ip_address=client_ip,
        details=f"Owner {owner.email} reactivated company {company.code} ({company.name}). Reason: {req.reason.strip()}",
        business_id=0,
    )
    db.commit()
    return {
        "id": company.id,
        "code": company.code,
        "name": company.name,
        "status": company.status,
    }
