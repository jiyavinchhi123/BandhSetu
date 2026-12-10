import os
import hmac
import uuid
import secrets
from datetime import datetime, timedelta
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.core.config import settings
from app.core.security import verify_password, create_access_token
from app.core.rate_limiter import rate_limit
from app.models.platform_user import PlatformUser
from app.models.platform_session import PlatformSession
from app.models.platform_mfa_challenge import PlatformMfaChallenge
from app.api.deps import get_current_platform_user
from app.services.email_service import EmailService
from app.services.access_control_service import access_control_service
from app.utils.formatters import format_ist_datetime
from app.schemas.platform import (
    PlatformLoginRequest,
    PlatformMfaChallengeResponse,
    PlatformMfaVerifyRequest,
    PlatformTokenResponse,
    PlatformUserResponse,
    PlatformSessionResponse,
)

router = APIRouter()


def _to_platform_user_response(u: PlatformUser) -> PlatformUserResponse:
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


@router.post("/login", response_model=PlatformMfaChallengeResponse, summary="Platform Login (Step 1: Mandatory MFA Challenge)")
def platform_login(
    req: PlatformLoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """
    Authenticates platform email & password and ALWAYS issues a mandatory,
    single-use, expiring MFA challenge. Never issues a JWT or session before MFA.
    """
    clean_email = req.email.strip().lower()
    client_ip = request.client.host if request.client else "unknown"
    user_agent = (request.headers.get("user-agent") or "unknown")[:255]

    plat_user = db.query(PlatformUser).filter(PlatformUser.email.ilike(clean_email)).first()

    if plat_user and plat_user.login_locked_until and plat_user.login_locked_until > datetime.utcnow():
        mins_left = max(1, int((plat_user.login_locked_until - datetime.utcnow()).total_seconds() // 60) + 1)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Platform account temporarily locked. Try again in {mins_left} minute(s)."
        )

    if not plat_user or not verify_password(req.password, plat_user.hashed_password):
        if plat_user:
            plat_user.failed_login_attempts = (plat_user.failed_login_attempts or 0) + 1
            if plat_user.failed_login_attempts >= settings.MAX_FAILED_LOGIN_ATTEMPTS:
                plat_user.login_locked_until = datetime.utcnow() + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
                db.commit()
                access_control_service.log_audit(
                    db=db,
                    action="PLATFORM_LOGIN_LOCKED",
                    user_email=plat_user.email,
                    user_role=plat_user.role,
                    ip_address=client_ip,
                    user_agent=user_agent,
                    details=f"Platform account locked for {settings.LOGIN_LOCKOUT_MINUTES}m after failed attempts.",
                    business_id=0,
                )
                try:
                    from app.services.notification_service import NotificationService
                    NotificationService.notify_event_async(
                        notification_type="SECURITY",
                        event_key=f"platform_lockout:{plat_user.id}",
                        severity="CRITICAL",
                        title="Platform Account Brute-Force Lockout",
                        sanitized_message=f"Platform account {EmailService.mask_email(plat_user.email)} locked for {settings.LOGIN_LOCKOUT_MINUTES}m after repeated failed logins.",
                    )
                except Exception:
                    pass
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many failed login attempts. Platform account temporarily locked."
                )
            db.commit()

        access_control_service.log_audit(
            db=db,
            action="PLATFORM_LOGIN_FAILED",
            user_email=clean_email,
            ip_address=client_ip,
            user_agent=user_agent,
            details="Invalid platform email or password.",
            business_id=0,
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid platform credentials.")

    if not plat_user.is_active or plat_user.is_locked:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Platform account is inactive or locked.")

    if not plat_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "EMAIL_VERIFICATION_REQUIRED",
                "message": "Please verify your email address before accessing BandhSetu.",
            },
        )

    # Invalidate prior unused MFA challenges
    db.query(PlatformMfaChallenge).filter(
        PlatformMfaChallenge.platform_user_id == plat_user.id,
        PlatformMfaChallenge.is_used == False,
    ).update({PlatformMfaChallenge.is_used: True})

    challenge_token = secrets.token_urlsafe(32)
    mfa_code = f"{secrets.randbelow(900000) + 100000}"
    challenge = PlatformMfaChallenge(
        challenge_token=challenge_token,
        platform_user_id=plat_user.id,
        code_hash=PlatformMfaChallenge.hash_code(challenge_token, mfa_code),
        attempts=0,
        max_attempts=5,
        is_used=False,
        expires_at=datetime.utcnow() + timedelta(minutes=5),
    )
    db.add(challenge)
    db.commit()

    EmailService.send_otp_email(
        to_email=plat_user.email,
        recipient_name=plat_user.full_name,
        otp=mfa_code,
        purpose_label="Platform MFA Verification",
    )
    masked = EmailService.mask_email(plat_user.email)
    access_control_service.log_audit(
        db=db,
        action="PLATFORM_LOGIN_MFA_ISSUED",
        user_email=plat_user.email,
        user_role=plat_user.role,
        ip_address=client_ip,
        user_agent=user_agent,
        details=f"Issued mandatory platform MFA challenge to {masked}.",
        business_id=0,
    )

    is_dev = settings.DEBUG or os.getenv("TESTING") == "1"
    return PlatformMfaChallengeResponse(
        mfa_required=True,
        challenge_token=challenge_token,
        masked_recipient=masked,
        expires_in_seconds=300,
        message=f"Mandatory MFA verification required. Code sent to {masked}.",
        dev_mfa_code=mfa_code if is_dev else None,
    )


@router.post("/verify-mfa", response_model=PlatformTokenResponse, summary="Platform Login (Step 2: Verify MFA & Issue Platform JWT)")
def platform_verify_mfa(
    req: PlatformMfaVerifyRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=15, window_seconds=60)),
):
    """Verifies mandatory platform MFA challenge and issues a platform-scoped JWT + PlatformSession."""
    client_ip = request.client.host if request.client else "unknown"
    user_agent = (request.headers.get("user-agent") or "unknown")[:255]

    challenge = db.query(PlatformMfaChallenge).filter(
        PlatformMfaChallenge.challenge_token == req.challenge_token,
        PlatformMfaChallenge.is_used == False,
    ).first()

    if not challenge or challenge.is_expired():
        if challenge and not challenge.is_used:
            challenge.is_used = True
            db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Platform MFA challenge is invalid or expired.")

    if challenge.attempts >= challenge.max_attempts:
        challenge.is_used = True
        db.commit()
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many failed MFA attempts.")

    expected_hash = PlatformMfaChallenge.hash_code(challenge.challenge_token, req.code)
    if not hmac.compare_digest(expected_hash, challenge.code_hash):
        challenge.attempts += 1
        remaining = challenge.max_attempts - challenge.attempts
        if remaining <= 0:
            challenge.is_used = True
        db.commit()
        access_control_service.log_audit(
            db=db,
            action="PLATFORM_MFA_FAILED",
            ip_address=client_ip,
            user_agent=user_agent,
            details=f"Invalid platform MFA code for platform_user #{challenge.platform_user_id} ({challenge.attempts}/{challenge.max_attempts}).",
            business_id=0,
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid MFA code. {max(0, remaining)} attempt(s) remaining.")

    plat_user = db.query(PlatformUser).filter(PlatformUser.id == challenge.platform_user_id).first()
    if not plat_user or not plat_user.is_active or plat_user.is_locked:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Platform account is inactive or locked.")

    if not plat_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "EMAIL_VERIFICATION_REQUIRED",
                "message": "Please verify your email address before accessing BandhSetu.",
            },
        )

    # Suspicious login check
    if (plat_user.last_login_ip and plat_user.last_login_ip != client_ip) or (
        plat_user.last_login_user_agent and plat_user.last_login_user_agent != user_agent
    ):
        EmailService.send_security_alert_email(
            to_email=plat_user.email,
            recipient_name=plat_user.full_name,
            alert_title="New Platform Login Detected",
            alert_message="A new platform-level sign-in was completed from a new IP or device.",
            ip_address=client_ip,
            device_info=PlatformSession.parse_device_label(user_agent),
            timestamp_ist=format_ist_datetime(),
        )

    challenge.is_used = True
    plat_user.failed_login_attempts = 0
    plat_user.login_locked_until = None
    plat_user.last_login_at = datetime.utcnow()
    plat_user.last_login_ip = client_ip
    plat_user.last_login_user_agent = user_agent

    session_id = str(uuid.uuid4())
    now_utc = datetime.utcnow()
    plat_session = PlatformSession(
        session_id=session_id,
        platform_user_id=plat_user.id,
        ip_address=client_ip,
        user_agent=user_agent,
        device_label=PlatformSession.parse_device_label(user_agent),
        is_active=True,
        created_at=now_utc,
        last_activity_at=now_utc,
        expires_at=now_utc + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    db.add(plat_session)
    db.commit()
    db.refresh(plat_user)

    token = create_access_token({
        "sub": f"platform:{plat_user.id}",
        "jti": session_id,
        "scope": "platform",
        "aud": "bandhsetu-platform",
        "email": plat_user.email,
        "role": plat_user.role,
        "token_version": plat_user.token_version,
    })

    access_control_service.log_audit(
        db=db,
        action="PLATFORM_LOGIN_SUCCESS",
        user_email=plat_user.email,
        user_role=plat_user.role,
        ip_address=client_ip,
        user_agent=user_agent,
        details=f"Platform login verified via MFA for {plat_user.role}.",
        business_id=0,
    )

    return PlatformTokenResponse(
        access_token=token,
        token_type="bearer",
        scope="platform",
        user=_to_platform_user_response(plat_user),
    )


@router.get("/me", response_model=PlatformUserResponse, summary="Get Current Platform User")
def platform_me(plat_user: PlatformUser = Depends(get_current_platform_user)):
    return _to_platform_user_response(plat_user)


@router.post("/logout", summary="Logout Platform Session")
def platform_logout(
    request: Request,
    plat_user: PlatformUser = Depends(get_current_platform_user),
    db: Session = Depends(get_db),
):
    current_sid = getattr(plat_user, "_current_session_id", None)
    if current_sid:
        db.query(PlatformSession).filter(
            PlatformSession.session_id == current_sid,
            PlatformSession.platform_user_id == plat_user.id,
        ).update({
            PlatformSession.is_active: False,
            PlatformSession.revoked_at: datetime.utcnow(),
            PlatformSession.revoke_reason: "USER_LOGOUT",
        })
    plat_user.token_version += 1
    db.commit()

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="PLATFORM_LOGOUT",
        user_email=plat_user.email,
        user_role=plat_user.role,
        ip_address=client_ip,
        details="Platform user logged out.",
        business_id=0,
    )
    return {"message": "Platform session invalidated."}


@router.get("/sessions", response_model=List[PlatformSessionResponse], summary="List Active Platform Sessions")
def list_platform_sessions(
    plat_user: PlatformUser = Depends(get_current_platform_user),
    db: Session = Depends(get_db),
):
    sessions = db.query(PlatformSession).filter(
        PlatformSession.platform_user_id == plat_user.id,
        PlatformSession.is_active == True,
    ).order_by(PlatformSession.last_activity_at.desc()).all()
    current_sid = getattr(plat_user, "_current_session_id", None)
    return [
        PlatformSessionResponse(
            session_id=s.session_id,
            ip_address=s.ip_address,
            device_label=s.device_label,
            is_active=s.is_active,
            is_current=bool(current_sid and s.session_id == current_sid),
            created_at=s.created_at,
            last_activity_at=s.last_activity_at,
            expires_at=s.expires_at,
        )
        for s in sessions
    ]


@router.delete("/sessions/{session_id}", summary="Revoke a Platform Session")
def revoke_platform_session(
    session_id: str,
    request: Request,
    plat_user: PlatformUser = Depends(get_current_platform_user),
    db: Session = Depends(get_db),
):
    sess = db.query(PlatformSession).filter(
        PlatformSession.session_id == session_id,
        PlatformSession.platform_user_id == plat_user.id,
    ).first()
    if not sess:
        raise HTTPException(status_code=404, detail="Platform session not found.")
    sess.is_active = False
    sess.revoked_at = datetime.utcnow()
    sess.revoke_reason = "REVOKED_BY_USER"
    db.commit()

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="PLATFORM_SESSION_REVOKED",
        user_email=plat_user.email,
        user_role=plat_user.role,
        ip_address=client_ip,
        details=f"Revoked platform session {session_id}.",
        business_id=0,
    )
    return {"message": "Platform session revoked."}
