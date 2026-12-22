from datetime import datetime, timedelta
from typing import Generator, Optional
from fastapi import Depends, HTTPException, status, Query
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from app.database.session import get_db
from app.core.config import settings
from app.core.security import decode_access_token
from app.models.user import User
from app.models.user_session import UserSession
from app.services.access_control_service import access_control_service

reusable_oauth2 = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/login",
    auto_error=False
)


def get_current_user(
    db: Session = Depends(get_db),
    token: Optional[str] = Depends(reusable_oauth2),
) -> User:
    """
    Validates JWT token from the Authorization Bearer header,
    verifies user existence, active status,
    and enforces server-side Manager operating hours and lock status.
    """
    effective_token = token
    if not effective_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(effective_token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session token. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Hard scope boundary: Platform tokens can NEVER access company tenant endpoints
    if payload.get("scope") == "platform" or payload.get("aud") == "bandhsetu-platform":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform tokens cannot access company business endpoints.",
        )

    user_id = payload.get("sub")
    token_version = payload.get("token_version", 1)

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token payload is missing subject identity.",
        )

    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User account no longer exists.",
        )

    # Invalidate session if token_version, role, or business_id claims don't match live DB
    if user.token_version != token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been revoked by an administrative action. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token_role = payload.get("role")
    token_business_id = payload.get("business_id")
    expected_business_id = user.business_id if user.business_id is not None else 1
    if token_role != user.role or token_business_id != expected_business_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token claims are stale or mismatched. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Verify account status for Admin accounts (Managers are checked in verify_manager_access_or_raise with structured 403)
    if user.is_admin() and (not user.is_active or user.is_locked):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Administrator account is inactive or locked. Please contact your Primary Admin.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email address before accessing BandhSetu.",
        )

    # Enforce per-session tracking and automatic inactivity expiration
    session_id = payload.get("jti")
    if session_id:
        user_session = db.query(UserSession).filter(
            UserSession.session_id == session_id,
            UserSession.user_id == user.id
        ).first()
        if not user_session or not user_session.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="This session has been revoked. Please log in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        now_utc = datetime.utcnow()
        inactivity_limit = timedelta(minutes=settings.SESSION_INACTIVITY_TIMEOUT_MINUTES)
        if now_utc > user_session.expires_at or (now_utc - user_session.last_activity_at) > inactivity_limit:
            user_session.is_active = False
            user_session.revoked_at = now_utc
            user_session.revoke_reason = "INACTIVITY_TIMEOUT" if (now_utc - user_session.last_activity_at) > inactivity_limit else "SESSION_EXPIRED"
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Your session expired due to inactivity. Please log in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Refresh last_activity_at & slide session expiration (throttled to every 30s to keep DB writes light)
        if (now_utc - user_session.last_activity_at).total_seconds() >= 30:
            user_session.last_activity_at = now_utc
            user_session.expires_at = now_utc + inactivity_limit
            db.commit()

    setattr(user, "_current_session_id", session_id)

    # Enforce Company-Level Suspension and Deletion
    if user.business_id:
        from app.models.company import Company
        company = db.query(Company).filter(Company.id == user.business_id).first()
        if company:
            if company.is_deleted:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This company account has been closed and deleted.",
                )
            if company.status in ("Suspended", "SUSPENDED"):
                suspension_msg = company.suspension_reason or "Company account restricted by administrator."
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Company '{company.name}' ({company.code}) has been restricted/suspended: {suspension_msg}. All company records are preserved safely.",
                )
            if company.status == "PENDING_REVIEW":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Company '{company.name}' ({company.code}) is pending Platform Owner review and approval.",
                )
            if company.status == "REJECTED":
                rej_msg = company.rejection_reason or "Registration was not approved."
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Company '{company.name}' ({company.code}) registration was rejected: {rej_msg}.",
                )

    # Enforce access hours and lock conditions for managers on every protected endpoint
    access_control_service.verify_manager_access_or_raise(user, db=db)

    return user


def require_primary_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """Requires the authenticated user to be the company's Primary Admin."""
    if not current_user.is_admin() or not current_user.is_primary_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Primary Admin privileges are required for this action.",
        )
    return current_user


def require_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """Requires the authenticated user to be an Admin/Owner."""
    if not current_user.is_admin():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Admin / Owner privileges required for this action.",
        )
    return current_user


def require_manager_or_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """Allows either Manager (within valid hours) or Admin."""
    return current_user


def require_system_backup_operator(
    current_user: User = Depends(get_current_user),
) -> User:
    """
    Temporary pre-platform-owner gate isolating system-wide DB diagnostics,
    backup, and PITR restore operations from regular tenant Admin permissions.
    NOTE: Must be switched to PLATFORM_OWNER once platform roles are introduced.
    """
    if not (current_user.is_admin() and current_user.is_primary_admin and (current_user.business_id or 1) == 1):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: System-wide backup and diagnostic operations are restricted to authorized platform operators.",
        )
    return current_user


# =====================================================================
# Platform-Level Authentication & RBAC Dependencies (Isolated Scope)
# =====================================================================

def get_current_platform_user(
    db: Session = Depends(get_db),
    token: Optional[str] = Depends(reusable_oauth2),
):
    """
    Validates a platform-scoped JWT ('scope': 'platform', 'aud': 'bandhsetu-platform'),
    verifies live PlatformUser status, role, token_version, and active PlatformSession.
    Rejects all company tenant tokens.
    """
    from app.models.platform_user import PlatformUser
    from app.models.platform_session import PlatformSession

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Platform authentication credentials were not provided.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(token, audience="bandhsetu-platform")
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired platform session token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if payload.get("scope") != "platform" or payload.get("aud") != "bandhsetu-platform":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Company tokens cannot access platform endpoints.",
        )

    raw_sub = str(payload.get("sub") or "")
    if not raw_sub.startswith("platform:"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid platform token subject.",
        )
    try:
        plat_user_id = int(raw_sub.split(":", 1)[1])
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid platform token subject.")

    plat_user = db.query(PlatformUser).filter(PlatformUser.id == plat_user_id).first()
    if not plat_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Platform account no longer exists.")

    if not plat_user.is_active or plat_user.is_locked:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Platform account is inactive or locked.")

    if not plat_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email address before accessing BandhSetu.",
        )

    if plat_user.token_version != payload.get("token_version", 1) or plat_user.role != payload.get("role"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Platform session claims are stale or revoked. Please log in again.",
        )

    session_id = payload.get("jti")
    if not session_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing platform session identifier.")

    plat_session = db.query(PlatformSession).filter(
        PlatformSession.session_id == session_id,
        PlatformSession.platform_user_id == plat_user.id,
    ).first()
    if not plat_session or not plat_session.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Platform session has been revoked.")

    now_utc = datetime.utcnow()
    inactivity_limit = timedelta(minutes=settings.SESSION_INACTIVITY_TIMEOUT_MINUTES)
    if now_utc > plat_session.expires_at or (now_utc - plat_session.last_activity_at) > inactivity_limit:
        plat_session.is_active = False
        plat_session.revoked_at = now_utc
        plat_session.revoke_reason = "INACTIVITY_TIMEOUT" if (now_utc - plat_session.last_activity_at) > inactivity_limit else "SESSION_EXPIRED"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Platform session expired due to inactivity.",
        )

    if (now_utc - plat_session.last_activity_at).total_seconds() >= 30:
        plat_session.last_activity_at = now_utc
        db.commit()

    setattr(plat_user, "_current_session_id", session_id)
    return plat_user


def require_platform_owner(
    plat_user=Depends(get_current_platform_user),
):
    from app.models.platform_user import PLATFORM_OWNER_ROLE
    if plat_user.role != PLATFORM_OWNER_ROLE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: PLATFORM_OWNER privileges required.",
        )
    return plat_user


def require_platform_developer(
    plat_user=Depends(get_current_platform_user),
):
    from app.models.platform_user import VALID_PLATFORM_ROLES
    if plat_user.role not in VALID_PLATFORM_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Platform privileges required.",
        )
    return plat_user


def require_platform_permission(permission: str):
    """Granular permission dependency for PLATFORM_DEVELOPER; PLATFORM_OWNER passes all."""
    def _dep(plat_user=Depends(require_platform_developer)):
        if not plat_user.has_permission(permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied: Missing required platform permission '{permission}'.",
            )
        return plat_user
    return _dep


def require_any_platform_permission(*permissions: str):
    """Allows access if PLATFORM_OWNER or if PLATFORM_DEVELOPER holds any of the listed permissions."""
    def _dep(plat_user=Depends(require_platform_developer)):
        if not any(plat_user.has_permission(p) for p in permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied: Missing required platform permission ({', '.join(permissions)}).",
            )
        return plat_user
    return _dep

