import os
import uuid
import hmac
import secrets
import smtplib
from datetime import datetime, timedelta
from typing import List, Union
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import or_, func
from app.database.session import get_db
from app.core.security import verify_password, hash_password, create_access_token
from app.models.user import User
from app.models.company import Company
from app.models.audit_log import AuditLog
from app.models.password_reset import PasswordResetOTP
from app.models.user_session import UserSession
from app.models.user_invitation import UserInvitation
from app.models.mfa_challenge import MfaChallenge
from app.core.config import settings
from app.schemas.auth import (
    LoginRequest,
    TokenResponse,
    UserResponse,
    CompanyRegisterRequest,
    PasswordResetRequest,
    ProfileUpdateRequest,
    ProfileUpdateResponse,
    ManagerRegisterRequest,
    ForgotPasswordRequestOTP,
    ForgotPasswordRequestOTPResponse,
    ForgotPasswordVerifyOTP,
    ForgotPasswordVerifyOTPResponse,
    ForgotPasswordResetPassword,
    ForgotPasswordResetPasswordResponse,
    SMTPConfigRequest,
    SMTPConfigResponse,
    UserInvitationCreateRequest,
    UserInvitationResponse,
    UserInvitationVerifyResponse,
    UserInvitationAcceptRequest,
    ContactVerificationRequestOTP,
    ContactVerificationConfirmOTP,
    ContactVerificationResponse,
    UserSessionResponse,
    SessionRevokeResponse,
    SecurityAlertResponse,
    MfaChallengeResponse,
    MfaVerifyRequest,
    MfaToggleRequest,
)
from app.services.access_control_service import access_control_service
from app.services.sms_service import SMSService
from app.services.email_service import EmailService
from app.utils.formatters import format_ist_datetime, get_current_ist_time
from app.api.deps import get_current_user, require_admin
from app.core.rate_limiter import rate_limit

router = APIRouter()


def _create_user_session(db: Session, user: User, request: Request) -> str:
    """Creates a tracked UserSession record and returns its unique session_id (jti)."""
    client_ip = request.client.host if request.client else "unknown"
    user_agent = (request.headers.get("user-agent") or "unknown")[:255]
    session_id = str(uuid.uuid4())
    now_utc = datetime.utcnow()
    session_obj = UserSession(
        session_id=session_id,
        user_id=user.id,
        business_id=user.business_id or 1,
        ip_address=client_ip,
        user_agent=user_agent,
        device_label=UserSession.parse_device_label(user_agent),
        is_active=True,
        created_at=now_utc,
        last_activity_at=now_utc,
        expires_at=now_utc + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    db.add(session_obj)
    db.commit()
    return session_id


def _issue_token_response(db: Session, user: User, company: Company | None, request: Request) -> TokenResponse:
    """Creates a tracked UserSession, mints a signed JWT, and builds TokenResponse."""
    session_id = _create_user_session(db, user, request)
    token_payload = {
        "sub": str(user.id),
        "jti": session_id,
        "email": user.email,
        "role": user.role,
        "business_id": user.business_id or (company.id if company else 1),
        "company_name": company.name if company else "Vinchhi Bandhej",
        "company_code": company.code if company else "COMP-0001",
        "is_primary_admin": bool(user.is_primary_admin),
        "token_version": user.token_version,
    }
    token = create_access_token(token_payload)

    is_ext = False
    ext_str = None
    if user.temporary_extension_until:
        ext_str = format_ist_datetime(user.temporary_extension_until)
        is_ext = True

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        role=user.role,
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        phone=user.phone,
        business_id=user.business_id or (company.id if company else 1),
        company_name=company.name if company else "Vinchhi Bandhej",
        company_code=company.code if company else "COMP-0001",
        is_primary_admin=bool(user.is_primary_admin),
        access_start_time=user.access_start_time,
        access_end_time=user.access_end_time,
        is_extended=is_ext,
        extension_until=ext_str,
        server_time_ist=format_ist_datetime()
    )


@router.post("/login", response_model=Union[TokenResponse, MfaChallengeResponse], summary="User & Manager Login (Company, Email or Phone)")
def login(
    req: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """
    Authenticates Admin or Manager using company name, email address or mobile number, and password.
    Server-side enforces Manager operating window and manual lock status.
    """
    identifier = req.identifier.strip()
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    # Resolve company strictly by unique Company ID (for both Admins and Managers)
    company = None
    comp_ref = (req.company_name or "").strip()
    if comp_ref:
        company = db.query(Company).filter(
            func.lower(Company.code) == func.lower(comp_ref)
        ).first()
        if not company:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Company ID. Please enter your 10-digit Company ID."
            )
    elif os.getenv("TESTING") != "1":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="10-digit Company ID is required to sign in."
        )

    # Normalize identifier for phone lookup (support with/without spaces, +91, dashes)
    clean_phone = identifier.replace(" ", "").replace("-", "")
    phone_variants = {identifier, clean_phone}
    digits_only = "".join(ch for ch in identifier if ch.isdigit())
    if digits_only:
        phone_variants.add(digits_only)
        if len(digits_only) == 10:
            phone_variants.add(f"+91{digits_only}")
            phone_variants.add(f"+91 {digits_only}")
        elif len(digits_only) == 12 and digits_only.startswith("91"):
            phone_variants.add(f"+{digits_only}")
            phone_variants.add(digits_only[2:])

    # Find user by email OR phone variants
    user_query = db.query(User).filter(
        or_(
            User.email.ilike(identifier),
            User.phone.in_(list(phone_variants))
        )
    )
    if company:
        user_query = user_query.filter(User.business_id == company.id)

    user = user_query.first()

    # Check account-level brute-force lockout before password verification
    if user and user.login_locked_until and user.login_locked_until > datetime.utcnow():
        mins_left = max(1, int((user.login_locked_until - datetime.utcnow()).total_seconds() // 60) + 1)
        access_control_service.log_audit(
            db=db,
            action="LOGIN_BLOCKED_BRUTE_FORCE",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role,
            ip_address=client_ip,
            user_agent=user_agent,
            details=f"Login blocked due to temporary brute-force lockout ({mins_left}m remaining)."
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Account temporarily locked due to too many incorrect login attempts. Please try again in {mins_left} minute(s) or reset your password via OTP."
        )

    if not user or not verify_password(req.password, user.hashed_password):
        if user:
            user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
            if user.failed_login_attempts >= settings.MAX_FAILED_LOGIN_ATTEMPTS:
                user.login_locked_until = datetime.utcnow() + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
                db.commit()
                access_control_service.log_audit(
                    db=db,
                    action="LOGIN_LOCKED_BRUTE_FORCE",
                    user_id=user.id,
                    user_email=user.email,
                    user_role=user.role,
                    ip_address=client_ip,
                    user_agent=user_agent,
                    details=f"Account locked for {settings.LOGIN_LOCKOUT_MINUTES} minutes after {user.failed_login_attempts} failed login attempts."
                )
                EmailService.send_security_alert_email(
                    to_email=user.email,
                    recipient_name=user.full_name,
                    alert_title="Suspicious Login Attempts — Account Temporarily Locked",
                    alert_message=(
                        f"We detected {user.failed_login_attempts} consecutive failed login attempts on your account. "
                        f"Sign-in has been temporarily locked for {settings.LOGIN_LOCKOUT_MINUTES} minutes."
                    ),
                    ip_address=client_ip,
                    device_info=UserSession.parse_device_label(user_agent),
                    timestamp_ist=format_ist_datetime(),
                )
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many incorrect login attempts. Your account has been temporarily locked for {settings.LOGIN_LOCKOUT_MINUTES} minutes."
                )
            db.commit()

        access_control_service.log_audit(
            db=db,
            action="LOGIN_FAILED",
            user_id=user.id if user else None,
            user_email=identifier,
            ip_address=client_ip,
            user_agent=user_agent,
            details="Invalid username, company, phone number, or password"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials. Please verify your company name, email/phone, and password."
        )

    # Require verified email before granting access to BandhSetu
    if not user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "EMAIL_VERIFICATION_REQUIRED",
                "message": "Please verify your email address before accessing BandhSetu.",
            },
        )

    # If company wasn't resolved by input, resolve user's assigned company
    if not company:
        company = db.query(Company).filter(Company.id == (user.business_id or 1)).first()

    # Company-level status enforcement: Block access if suspended or deleted while preserving all data
    if company:
        if company.is_deleted:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Company '{company.name}' ({company.code}) has been closed and deleted."
            )
        if company.status in ("Suspended", "SUSPENDED"):
            suspension_msg = company.suspension_reason or "Company account restricted by administrator."
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Company '{company.name}' ({company.code}) account is restricted/suspended: {suspension_msg}. All company data is safely preserved."
            )
        if company.status == "PENDING_REVIEW":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Company '{company.name}' ({company.code}) is pending Platform Owner review and approval."
            )
        if company.status == "REJECTED":
            rej_msg = company.rejection_reason or "Registration was not approved."
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Company '{company.name}' ({company.code}) registration was rejected: {rej_msg}."
            )

    # Both Admins and Managers must sign in using the exact Company ID
    provided_comp_ref = (req.company_name or "").strip().lower()
    actual_comp_code = (company.code or "").strip().lower() if company else ""
    if (provided_comp_ref or os.getenv("TESTING") != "1") and (not actual_comp_code or provided_comp_ref != actual_comp_code):
        access_control_service.log_audit(
            db=db,
            action="LOGIN_BLOCKED_COMPANY_ID",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role,
            ip_address=client_ip,
            user_agent=user_agent,
            details="Login rejected: exact 10-digit Company ID is required.",
            business_id=user.business_id or 1,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Please sign in using your exact 10-digit Company ID.",
        )

    # For managers, enforce approval status, operating hours, and lock status immediately on login attempt!
    if user.is_manager():
        if not user.is_active:
            reason = (
                "Manager account registration is pending Admin approval. You will be able to log in once approved by the workshop administrator."
                if user.lock_reason == "PENDING_APPROVAL"
                else "Manager account has been disabled by Owner."
            )
            code = "ACCOUNT_PENDING_APPROVAL" if user.lock_reason == "PENDING_APPROVAL" else "ACCOUNT_DISABLED"
            access_control_service.log_audit(
                db=db,
                action="LOGIN_BLOCKED_PENDING" if user.lock_reason == "PENDING_APPROVAL" else "LOGIN_BLOCKED_DISABLED",
                user_id=user.id,
                user_email=user.email,
                user_role=user.role,
                ip_address=client_ip,
                user_agent=user_agent,
                details=reason
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": code,
                    "message": reason,
                    "server_time_ist": format_ist_datetime(),
                    "role": user.role,
                }
            )

        permitted, reason = access_control_service.is_within_operating_hours(user)
        if not permitted:
            action_code = "LOGIN_BLOCKED_LOCKED" if user.is_locked else "LOGIN_BLOCKED_HOURS"
            access_control_service.log_audit(
                db=db,
                action=action_code,
                user_id=user.id,
                user_email=user.email,
                user_role=user.role,
                ip_address=client_ip,
                user_agent=user_agent,
                details=reason
            )
            # Raise 403 Forbidden with structured code
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "ACCOUNT_LOCKED" if user.is_locked else "ACCESS_HOURS_EXPIRED",
                    "message": reason,
                    "server_time_ist": format_ist_datetime(),
                    "role": user.role,
                    "emergency_contact": access_control_service.get_company_admin_contact(db, user.business_id),
                }
            )

    # Detect suspicious login (unrecognized IP/device or login following multiple failed attempts)
    is_new_ip = bool(user.last_login_ip and user.last_login_ip != client_ip)
    is_new_device = bool(user.last_login_user_agent and user.last_login_user_agent != user_agent[:255])
    had_failed_attempts = (user.failed_login_attempts or 0) >= 3
    if is_new_ip or is_new_device or had_failed_attempts:
        reasons = []
        if is_new_ip:
            reasons.append(f"new IP ({client_ip})")
        if is_new_device:
            reasons.append("new device/browser")
        if had_failed_attempts:
            reasons.append(f"following {user.failed_login_attempts} failed attempts")
        reason_text = ", ".join(reasons)
        access_control_service.log_audit(
            db=db,
            action="SUSPICIOUS_LOGIN_DETECTED",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role,
            ip_address=client_ip,
            user_agent=user_agent,
            details=f"Suspicious login detected: {reason_text}."
        )
        EmailService.send_security_alert_email(
            to_email=user.email,
            recipient_name=user.full_name,
            alert_title="Suspicious Login Detected",
            alert_message=f"A new sign-in to your BandhSetu account was detected ({reason_text}).",
            ip_address=client_ip,
            device_info=UserSession.parse_device_label(user_agent),
            timestamp_ist=format_ist_datetime(),
        )

    # If MFA is enabled on this account, issue a separate expiring, single-use MFA challenge
    # and DO NOT issue a session or full JWT until MFA verification succeeds.
    if user.mfa_enabled:
        db.query(MfaChallenge).filter(
            MfaChallenge.user_id == user.id,
            MfaChallenge.is_used == False,
        ).update({MfaChallenge.is_used: True})

        challenge_token = secrets.token_urlsafe(32)
        mfa_code = f"{secrets.randbelow(900000) + 100000}"
        challenge = MfaChallenge(
            challenge_token=challenge_token,
            user_id=user.id,
            code_hash=MfaChallenge.hash_code(challenge_token, mfa_code),
            attempts=0,
            max_attempts=5,
            is_used=False,
            expires_at=datetime.utcnow() + timedelta(minutes=5),
        )
        db.add(challenge)
        db.commit()

        EmailService.send_otp_email(
            to_email=user.email,
            recipient_name=user.full_name,
            otp=mfa_code,
            purpose_label="login MFA verification",
        )
        masked_email = EmailService.mask_email(user.email)
        access_control_service.log_audit(
            db=db,
            action="MFA_CHALLENGE_ISSUED",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role,
            ip_address=client_ip,
            user_agent=user_agent,
            details=f"Issued MFA login challenge to {masked_email}."
        )
        is_dev = settings.DEBUG or os.getenv("TESTING") == "1"
        return MfaChallengeResponse(
            mfa_required=True,
            challenge_token=challenge_token,
            masked_recipient=masked_email,
            expires_in_seconds=300,
            message=f"MFA verification required. A 6-digit code was sent to {masked_email}.",
            dev_mfa_code=mfa_code if is_dev else None,
        )

    # Successful Login: Reset brute-force counters & update tracking metadata
    user.failed_login_attempts = 0
    user.login_locked_until = None
    user.last_login_at = datetime.utcnow()
    user.last_login_ip = client_ip
    user.last_login_user_agent = user_agent[:255]
    db.commit()

    access_control_service.log_audit(
        db=db,
        action="LOGIN_SUCCESS",
        user_id=user.id,
        user_email=user.email,
        user_role=user.role,
        ip_address=client_ip,
        user_agent=user_agent,
        details=f"Successful authentication via {identifier} for company {company.name if company else 'Default'}"
    )

    return _issue_token_response(db, user, company, request)


@router.post("/login/verify-mfa", response_model=TokenResponse, summary="Verify MFA Login Challenge & Issue Session Token")
def verify_login_mfa(
    req: MfaVerifyRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=15, window_seconds=60)),
):
    """Verifies a single-use, expiring MFA challenge and issues the full session JWT."""
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    challenge = db.query(MfaChallenge).filter(
        MfaChallenge.challenge_token == req.challenge_token,
        MfaChallenge.is_used == False,
    ).first()

    if not challenge or challenge.is_expired():
        if challenge and not challenge.is_used:
            challenge.is_used = True
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA challenge is invalid or has expired. Please log in again."
        )

    if challenge.attempts >= challenge.max_attempts:
        challenge.is_used = True
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed MFA attempts. Please initiate a new login."
        )

    expected_hash = MfaChallenge.hash_code(challenge.challenge_token, req.code)
    if not hmac.compare_digest(expected_hash, challenge.code_hash):
        challenge.attempts += 1
        remaining = challenge.max_attempts - challenge.attempts
        if remaining <= 0:
            challenge.is_used = True
        db.commit()
        access_control_service.log_audit(
            db=db,
            action="MFA_VERIFICATION_FAILED",
            user_id=challenge.user_id,
            ip_address=client_ip,
            user_agent=user_agent,
            details=f"Incorrect MFA code ({challenge.attempts}/{challenge.max_attempts})."
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid MFA code. {max(0, remaining)} attempt(s) remaining."
        )

    user = db.query(User).filter(User.id == challenge.user_id).first()
    if not user or not user.is_active or user.is_locked:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive or locked.")

    company = db.query(Company).filter(Company.id == (user.business_id or 1)).first()
    challenge.is_used = True
    user.failed_login_attempts = 0
    user.login_locked_until = None
    user.last_login_at = datetime.utcnow()
    user.last_login_ip = client_ip
    user.last_login_user_agent = user_agent[:255]
    db.commit()

    access_control_service.log_audit(
        db=db,
        action="MFA_LOGIN_SUCCESS",
        user_id=user.id,
        user_email=user.email,
        user_role=user.role,
        ip_address=client_ip,
        user_agent=user_agent,
        details="MFA challenge verified; full session issued."
    )
    return _issue_token_response(db, user, company, request)


@router.post("/mfa/toggle", summary="Enable or Disable MFA for Current Account")
def toggle_mfa(
    req: MfaToggleRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Requires password re-authentication to enable or disable MFA on the current user."""
    if not verify_password(req.password, current_user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect password.")

    current_user.mfa_enabled = bool(req.enabled)
    db.commit()

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="MFA_ENABLED" if req.enabled else "MFA_DISABLED",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role,
        ip_address=client_ip,
        details=f"User {'enabled' if req.enabled else 'disabled'} MFA."
    )
    return {"mfa_enabled": current_user.mfa_enabled, "message": f"MFA {'enabled' if req.enabled else 'disabled'} successfully."}


@router.post("/register-company", response_model=TokenResponse, status_code=status.HTTP_201_CREATED, summary="Create Company & Primary Admin")
def register_company(
    req: CompanyRegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """
    Creates a new company and designates the creator as Primary Admin.
    Generates unique COMP-XXXX ID.
    Enforces that company registration happens only once per business.
    Returns access token directly logging in the Primary Admin.
    """
    client_ip = request.client.host if request.client else "unknown"
    clean_company_name = req.company_name.strip()
    clean_email = req.email.strip().lower()

    # Normalize phone
    raw_phone = req.phone.strip()
    digits = "".join(ch for ch in raw_phone if ch.isdigit())
    clean_phone = f"+91{digits}" if len(digits) == 10 else raw_phone

    # 1. Company name uniqueness check (case-insensitive)
    existing_comp = db.query(Company).filter(
        func.lower(Company.name) == func.lower(clean_company_name)
    ).first()
    if existing_comp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A company with the name '{clean_company_name}' already exists. Please choose a different name or log in."
        )

    # 2. Check if admin email already registered
    existing_user = db.query(User).filter(User.email.ilike(clean_email)).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An account with email '{clean_email}' already exists. Please log in or use a different email."
        )

    # 2b. Check if admin phone already registered
    existing_phone_user = db.query(User).filter(User.phone == clean_phone).first()
    if existing_phone_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An account with mobile number '{clean_phone}' is already registered. Please log in or use a different phone number."
        )

    # 3. Generate unique 10-digit numeric Company ID
    company_code = ""
    for _ in range(25):
        candidate = str(secrets.randbelow(9_000_000_000) + 1_000_000_000)
        if not db.query(Company.id).filter(Company.code == candidate).first():
            company_code = candidate
            break
    if not company_code:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not generate a unique Company ID. Please try again.",
        )

    # 4. Create Company record
    initial_status = "PENDING_REVIEW" if settings.REQUIRE_COMPANY_APPROVAL else "Active"
    new_company = Company(
        code=company_code,
        name=clean_company_name,
        legal_name=req.legal_name.strip() if req.legal_name else clean_company_name,
        city=req.city or "Jamnagar",
        state=req.state or "Gujarat",
        phone=clean_phone,
        email=clean_email,
        status=initial_status,
    )
    db.add(new_company)
    db.flush()

    # 5. Create Primary Admin
    primary_admin = User(
        business_id=new_company.id,
        is_primary_admin=True,
        authorized_by_id=None,
        email=clean_email,
        phone=clean_phone,
        full_name=req.full_name.strip(),
        role="admin",
        hashed_password=hash_password(req.password.strip()),
        is_active=True,
        is_locked=False,
        is_email_verified=False,
        is_phone_verified=True,
        access_start_time="00:00",
        access_end_time="23:59",
        token_version=1,
    )
    db.add(primary_admin)
    db.flush()

    new_company.owner_admin_id = primary_admin.id
    db.commit()
    db.refresh(primary_admin)
    db.refresh(new_company)

    # 6. Audit log & notify Platform Owner asynchronously
    access_control_service.log_audit(
        db=db,
        action="COMPANY_REGISTERED_PENDING" if initial_status == "PENDING_REVIEW" else "COMPANY_REGISTERED",
        user_id=primary_admin.id,
        user_email=primary_admin.email,
        user_role="admin",
        ip_address=client_ip,
        details=f"New company '{clean_company_name}' ({company_code}) created with Primary Admin {primary_admin.email} (status={initial_status})",
        business_id=0,
    )
    try:
        from app.services.notification_service import NotificationService
        NotificationService.notify_company_registration(
            company_id=new_company.id,
            company_code=new_company.code,
            company_name=new_company.name,
            owner_name=primary_admin.full_name,
            owner_email=primary_admin.email,
            registered_at_ist=format_ist_datetime(),
            company_status=initial_status,
        )
    except Exception:
        pass

    # 7. Send mandatory email verification link & never issue an active session until verified
    try:
        from app.services.email_verification_service import EmailVerificationService
        EmailVerificationService.issue_and_send_verification(
            db,
            user_type="company",
            user_id=primary_admin.id,
            email=primary_admin.email,
            full_name=primary_admin.full_name,
        )
    except Exception:
        pass

    return TokenResponse(
        access_token="",
        token_type="bearer",
        role=primary_admin.role,
        user_id=primary_admin.id,
        full_name=primary_admin.full_name,
        email=primary_admin.email,
        phone=primary_admin.phone,
        business_id=new_company.id,
        company_name=new_company.name,
        company_code=new_company.code,
        is_primary_admin=True,
        access_start_time=primary_admin.access_start_time,
        access_end_time=primary_admin.access_end_time,
        is_extended=False,
        extension_until=None,
        server_time_ist=format_ist_datetime(),
    )


@router.get("/companies", summary="List registered companies")
def list_companies(db: Session = Depends(get_db)):
    """Returns active company names and codes for suggestions."""
    comps = db.query(Company).filter(Company.status.in_(["Active", "ACTIVE"])).order_by(Company.name.asc()).all()
    return [{"id": c.id, "name": c.name} for c in comps]


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED, summary="Manager Self-Registration (Pending Admin Approval)")
def register_manager(
    req: ManagerRegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """
    Self-registration endpoint for workshop managers.
    Newly registered accounts are created in inactive status (is_active=False) with
    lock_reason='PENDING_APPROVAL' until approved by an administrator.
    """
    client_ip = request.client.host if request.client else "unknown"
    clean_company_name = req.company_name.strip()
    clean_email = req.email.strip().lower()

    # Resolve target company strictly by exact unique Company ID (tenant-isolated & non-guessable)
    company = db.query(Company).filter(
        Company.is_deleted == False,
        func.lower(Company.code) == func.lower(clean_company_name),
    ).first()
    if not company:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid Company ID. Please enter the exact 10-digit Company ID provided by your Company Owner.",
        )
    if company.status in ("Suspended", "SUSPENDED", "REJECTED"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Company '{company.name}' ({company.code}) is not accepting manager registrations.",
        )

    # Format mobile number
    raw_phone = req.phone.strip()
    digits = "".join(ch for ch in raw_phone if ch.isdigit())
    if len(digits) == 10:
        clean_phone = f"+91{digits}"
    elif len(digits) == 12 and digits.startswith("91"):
        clean_phone = f"+{digits}"
    else:
        clean_phone = raw_phone

    # Check for existing email
    existing_email = db.query(User).filter(User.email.ilike(clean_email)).first()
    if existing_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email address already exists."
        )

    # Check for existing phone
    existing_phone = db.query(User).filter(User.phone == clean_phone).first()
    if existing_phone:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this mobile number already exists."
        )

    new_manager = User(
        business_id=company.id,
        email=clean_email,
        phone=clean_phone,
        full_name=req.full_name.strip(),
        hashed_password=hash_password(req.password.strip()),
        role="manager",
        is_active=False,  # Inactive until contact verification + admin approval
        is_locked=False,
        is_email_verified=False,
        is_phone_verified=False,
        lock_reason="PENDING_VERIFICATION",
        access_start_time=settings.DEFAULT_MANAGER_START_TIME,
        access_end_time=settings.DEFAULT_MANAGER_END_TIME,
        token_version=1
    )
    db.add(new_manager)
    db.commit()
    db.refresh(new_manager)

    try:
        from app.services.email_verification_service import EmailVerificationService
        EmailVerificationService.issue_and_send_verification(
            db,
            user_type="company",
            user_id=new_manager.id,
            email=new_manager.email,
            full_name=new_manager.full_name,
        )
    except Exception:
        pass

    access_control_service.log_audit(
        db=db,
        action="MANAGER_REGISTERED",
        user_id=new_manager.id,
        user_email=new_manager.email,
        user_role="manager",
        ip_address=client_ip,
        details=f"Manager self-registered for company '{company.name}' ({company.code}). Status: PENDING_VERIFICATION.",
        business_id=company.id,
    )

    return new_manager


@router.post("/logout", summary="Logout and invalidate session")
def logout(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Invalidates current session by bumping user token_version,
    preventing any future use of current JWT.
    """
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    current_session_id = getattr(current_user, "_current_session_id", None)
    if current_session_id:
        db.query(UserSession).filter(
            UserSession.session_id == current_session_id,
            UserSession.user_id == current_user.id
        ).update({
            UserSession.is_active: False,
            UserSession.revoked_at: datetime.utcnow(),
            UserSession.revoke_reason: "USER_LOGOUT",
        })
    current_user.token_version += 1
    db.commit()

    access_control_service.log_audit(
        db=db,
        action="LOGOUT",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role,
        ip_address=client_ip,
        user_agent=user_agent,
        details="User initiated secure logout"
    )

    return {"message": "Successfully logged out. Active session invalidated."}


@router.get("/me", response_model=UserResponse, summary="Get Current Authenticated User")
def get_me(
    current_user: User = Depends(get_current_user)
):
    """Returns the authenticated user profile, permissions, and timings."""
    return current_user


@router.put("/me", response_model=ProfileUpdateResponse, summary="Update Current User Profile & Login Credentials")
def update_me(
    req: ProfileUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Updates the authenticated user's Name, Mobile Number, Email ID, and Password.
    """
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    # 0. Prevent unauthorized self-escalation of role, admin status, or permissions
    if any(
        val is not None
        for val in (req.role, req.is_primary_admin, req.is_active, req.is_locked, req.business_id)
    ):
        access_control_service.log_audit(
            db=db,
            action="UNAUTHORIZED_ROLE_CHANGE_ATTEMPT",
            user_id=current_user.id,
            user_email=current_user.email,
            user_role=current_user.role,
            ip_address=client_ip,
            user_agent=user_agent,
            details="Blocked attempt by user to modify their own role, admin status, or account permissions."
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unauthorized: You cannot modify your own role, admin privileges, or account permissions."
        )

    # 1. Update Full Name
    if req.full_name is not None and req.full_name.strip():
        current_user.full_name = req.full_name.strip()

    # 2. Update Email ID (requires re-verification & revokes existing sessions)
    email_changed = False
    if req.email is not None and req.email.strip():
        clean_email = req.email.strip().lower()
        if clean_email != (current_user.email or "").strip().lower():
            existing_email = db.query(User).filter(
                User.email.ilike(clean_email),
                User.id != current_user.id
            ).first()
            if existing_email:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This email address is already in use by another account."
                )
            current_user.email = clean_email
            current_user.is_email_verified = False
            current_user.token_version += 1
            email_changed = True
            db.query(UserSession).filter(
                UserSession.user_id == current_user.id,
                UserSession.is_active == True
            ).update({
                UserSession.is_active: False,
                UserSession.revoked_at: datetime.utcnow(),
                UserSession.revoke_reason: "EMAIL_CHANGED",
            })

    # 3. Update Mobile Number
    if req.phone is not None and req.phone.strip():
        raw_phone = req.phone.strip()
        digits = "".join(ch for ch in raw_phone if ch.isdigit())
        if len(digits) == 10:
            clean_phone = f"+91{digits}"
        elif len(digits) == 12 and digits.startswith("91"):
            clean_phone = f"+{digits}"
        else:
            clean_phone = raw_phone

        existing_phone = db.query(User).filter(
            User.phone == clean_phone,
            User.id != current_user.id
        ).first()
        if existing_phone:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This mobile number is already registered to another account."
            )
        current_user.phone = clean_phone

    # 4. Update Password (if provided)
    new_token = None
    if req.password is not None and req.password.strip():
        # Verify old password
        if not req.old_password or not req.old_password.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please enter your current (old) password to set a new password."
            )
        if not verify_password(req.old_password.strip(), current_user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current (old) password is incorrect. Please verify and try again."
            )

        new_pwd = req.password.strip()
        if len(new_pwd) < 4:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="New password must be at least 4 characters long."
            )
        current_user.hashed_password = hash_password(new_pwd)
        current_user.token_version += 1
        # Revoke all prior active sessions
        db.query(UserSession).filter(
            UserSession.user_id == current_user.id,
            UserSession.is_active == True
        ).update({
            UserSession.is_active: False,
            UserSession.revoked_at: datetime.utcnow(),
            UserSession.revoke_reason: "PASSWORD_CHANGED",
        })
        new_session_id = _create_user_session(db, current_user, request)
        new_token = create_access_token(
            data={
                "sub": str(current_user.id),
                "jti": new_session_id,
                "role": current_user.role,
                "email": current_user.email,
                "business_id": current_user.business_id or 1,
                "is_primary_admin": bool(current_user.is_primary_admin),
                "token_version": current_user.token_version
            }
        )
        access_control_service.log_audit(
            db=db,
            action="PASSWORD_CHANGED",
            user_id=current_user.id,
            user_email=current_user.email,
            user_role=current_user.role,
            ip_address=client_ip,
            user_agent=user_agent,
            details="User changed password; all previous sessions revoked and security notification dispatched."
        )
        EmailService.send_security_alert_email(
            to_email=current_user.email,
            recipient_name=current_user.full_name,
            alert_title="Your BandhSetu Password Was Changed",
            alert_message="Your account password was just updated. All other active sessions have been signed out.",
            ip_address=client_ip,
            device_info=UserSession.parse_device_label(user_agent),
            timestamp_ist=format_ist_datetime(),
        )

    db.commit()
    db.refresh(current_user)

    if email_changed:
        new_token = None
        try:
            from app.services.email_verification_service import EmailVerificationService
            EmailVerificationService.issue_and_send_verification(
                db,
                user_type="company",
                user_id=current_user.id,
                email=current_user.email,
                full_name=current_user.full_name,
            )
        except Exception:
            pass

    access_control_service.log_audit(
        db=db,
        action="EMAIL_CHANGED_REVERIFICATION_REQUIRED" if email_changed else "PROFILE_UPDATED",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role,
        ip_address=client_ip,
        user_agent=user_agent,
        details=(
            f"User changed email to {current_user.email}; sessions revoked and verification email dispatched."
            if email_changed
            else "User updated login credentials / profile information"
        ),
    )

    return ProfileUpdateResponse(
        user=current_user,
        access_token=new_token,
        message=(
            "Email updated. Please verify your new email address before signing in again."
            if email_changed
            else "Login credentials and profile updated successfully."
        ),
    )


# =====================================================================
# Forgot Password – Email & Mobile OTP Verification Endpoints
# =====================================================================

@router.post(
    "/forgot-password/request-otp",
    response_model=ForgotPasswordRequestOTPResponse,
    summary="Request Password Reset OTP via Email (100% Free Lifetime) or SMS"
)
def request_forgot_password_otp(
    req: ForgotPasswordRequestOTP,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """
    Sends a cryptographically secure 6-digit OTP to the registered Email or Mobile number.
    - 100% Free Lifetime Delivery: Defaults to Email OTP (Gmail SMTP / Brevo) with zero telecom bills.
    - Timing-safe: Never reveals whether an unregistered email or mobile exists.
    - Rate-limited: Maximum 3 requests per 15 minutes with 60s cooldown.
    - Short expiry: OTP expires in 5 minutes.
    """
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    raw_input = (req.identifier or req.phone or "").strip()
    is_email_input = "@" in raw_input

    if req.channel in ("email", "sms"):
        channel = req.channel
    elif req.phone and not req.identifier:
        channel = "sms"
    elif is_email_input:
        channel = "email"
    else:
        channel = "email"

    clean_lookup_id = raw_input.lower() if is_email_input else SMSService.normalize_phone(raw_input)
    phone_variants = SMSService.get_phone_variants(raw_input) if not is_email_input else []

    # Timing-safe search for user by email OR phone variants
    user = None
    if is_email_input:
        user = db.query(User).filter(User.email.ilike(clean_lookup_id)).first()
    else:
        user = db.query(User).filter(
            or_(
                User.phone.in_(phone_variants),
                User.email.ilike(clean_lookup_id)
            )
        ).first()

    masked_recipient = (
        EmailService.mask_email(clean_lookup_id)
        if is_email_input
        else SMSService.mask_phone(clean_lookup_id)
    )

    if not user:
        # Run dummy hash to equalize response timing and prevent user enumeration
        PasswordResetOTP.hash_otp("dummy_identifier", "123456")
        access_control_service.log_audit(
            db=db,
            action="PASSWORD_RESET_OTP_UNREGISTERED_TARGET",
            ip_address=client_ip,
            user_agent=user_agent,
            details=f"Password reset OTP requested for unregistered identifier: {masked_recipient}"
        )
        return ForgotPasswordRequestOTPResponse(
            message=f"If an account matches this { 'email address' if is_email_input else 'mobile number' }, a 6-digit verification code has been dispatched.",
            channel=channel,
            cooldown_seconds=60,
            masked_recipient=masked_recipient,
            masked_phone=masked_recipient if not is_email_input else None,
            dev_otp=None
        )

    # If user exists, determine delivery target & channel
    chosen_channel = channel
    target_email = user.email
    target_phone = user.phone or (clean_lookup_id if not is_email_input else "")

    if chosen_channel == "sms" and target_phone:
        chosen_channel = "sms"
        masked_recipient = SMSService.mask_phone(target_phone)
    elif target_email:
        chosen_channel = "email"
        masked_recipient = EmailService.mask_email(target_email)
    elif target_phone:
        chosen_channel = "sms"
        masked_recipient = SMSService.mask_phone(target_phone)
    else:
        chosen_channel = "email"
        masked_recipient = EmailService.mask_email(target_email)

    # Enforce resend cooldown (60s) & rate limiting (max 3 per 15 mins)
    fifteen_mins_ago = datetime.utcnow() - timedelta(minutes=15)
    recent_otps = db.query(PasswordResetOTP).filter(
        or_(
            PasswordResetOTP.user_id == user.id,
            PasswordResetOTP.email == target_email,
            PasswordResetOTP.phone == target_phone
        ),
        PasswordResetOTP.created_at >= fifteen_mins_ago
    ).order_by(PasswordResetOTP.created_at.desc()).all()

    if len(recent_otps) >= 3:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many verification requests. For security reasons, please wait 15 minutes before requesting again."
        )

    if recent_otps:
        elapsed = (datetime.utcnow() - recent_otps[0].created_at).total_seconds()
        if elapsed < 60:
            remaining_cd = int(60 - elapsed)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Please wait {remaining_cd} seconds before requesting a new verification code."
            )

    # Invalidate previous unverified OTP sessions for this user
    for old_otp in recent_otps:
        if not old_otp.is_verified:
            old_otp.is_used = True

    # Generate 6-digit numeric OTP (100000 - 999999)
    otp_code = f"{secrets.randbelow(900000) + 100000}"
    # Salt hash using the clean user identifier
    hash_key = clean_lookup_id if clean_lookup_id else (target_email or target_phone)
    otp_hash = PasswordResetOTP.hash_otp(hash_key, otp_code)

    # Store hashed OTP in database with 5-minute expiry
    otp_record = PasswordResetOTP(
        phone=target_phone or None,
        email=target_email or None,
        channel=chosen_channel,
        user_id=user.id,
        otp_hash=otp_hash,
        attempts=0,
        max_attempts=5,
        is_verified=False,
        is_used=False,
        expires_at=datetime.utcnow() + timedelta(minutes=5),
        created_at=datetime.utcnow(),
    )
    db.add(otp_record)
    db.commit()

    # Dispatch via selected channel
    if chosen_channel == "email":
        EmailService.send_otp_email(
            to_email=target_email,
            recipient_name=user.full_name,
            otp=otp_code
        )
        success_msg = f"A 6-digit verification code has been sent to your registered email ({masked_recipient}). Valid for 5 minutes."
    else:
        SMSService.send_otp(clean_lookup_id, otp_code)
        success_msg = f"A 6-digit verification code has been sent via SMS to {masked_recipient}. Valid for 5 minutes."

    # Audit log (without logging the raw OTP!)
    access_control_service.log_audit(
        db=db,
        action="PASSWORD_RESET_OTP_REQUESTED",
        user_id=user.id,
        user_email=user.email,
        user_role=user.role,
        ip_address=client_ip,
        user_agent=user_agent,
        details=f"OTP dispatched via {chosen_channel.upper()} to {masked_recipient}. Expiry: 5 mins."
    )

    # In debug/testing mode, return dev_otp for automated tests and developer convenience
    is_dev = settings.DEBUG or os.getenv("TESTING") == "1"
    return ForgotPasswordRequestOTPResponse(
        message=success_msg,
        channel=chosen_channel,
        cooldown_seconds=60,
        masked_recipient=masked_recipient,
        masked_phone=masked_recipient if chosen_channel == "sms" else None,
        dev_otp=otp_code if is_dev else None
    )


@router.post(
    "/forgot-password/verify-otp",
    response_model=ForgotPasswordVerifyOTPResponse,
    summary="Verify Email or Mobile OTP Before Password Reset"
)
def verify_forgot_password_otp(
    req: ForgotPasswordVerifyOTP,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=15, window_seconds=60)),
):
    """
    Verifies the 6-digit OTP code against the backend database.
    - Limits failed attempts to 5 max before locking the OTP session.
    - Rejects expired OTPs (> 5 minutes).
    - Upon success, issues a single-use cryptographically random reset token.
    """
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    raw_input = (req.identifier or req.phone or "").strip()
    raw_otp = req.otp.strip()
    is_email = "@" in raw_input
    clean_id = raw_input.lower() if is_email else SMSService.normalize_phone(raw_input)
    phone_variants = SMSService.get_phone_variants(raw_input) if not is_email else []

    # Find the latest unused OTP record for this identifier
    query = db.query(PasswordResetOTP).filter(PasswordResetOTP.is_used == False)
    if is_email:
        query = query.filter(PasswordResetOTP.email.ilike(clean_id))
    else:
        query = query.filter(
            or_(
                PasswordResetOTP.phone == clean_id,
                PasswordResetOTP.phone.in_(phone_variants),
                PasswordResetOTP.email.ilike(clean_id)
            )
        )
    otp_record = query.order_by(PasswordResetOTP.id.desc()).first()

    masked_target = EmailService.mask_email(clean_id) if is_email else SMSService.mask_phone(clean_id)

    if not otp_record or otp_record.is_expired():
        access_control_service.log_audit(
            db=db,
            action="PASSWORD_RESET_OTP_EXPIRED",
            ip_address=client_ip,
            user_agent=user_agent,
            details=f"Verification attempted for expired or non-existent OTP: {masked_target}"
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification code is invalid or has expired (validity: 5 minutes). Please request a new OTP."
        )

    if otp_record.attempts >= otp_record.max_attempts:
        otp_record.is_used = True
        db.commit()
        access_control_service.log_audit(
            db=db,
            action="PASSWORD_RESET_OTP_LOCKED",
            user_id=otp_record.user_id,
            ip_address=client_ip,
            user_agent=user_agent,
            details="OTP session permanently locked due to excessive failed attempts."
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This verification code has been locked due to too many failed attempts. Please request a new code."
        )

    # Constant-time comparison with clean identifier
    expected_hash = PasswordResetOTP.hash_otp(clean_id, raw_otp)
    # Also support fallback hash against stored phone/email if user input formatting varied slightly
    matches = hmac.compare_digest(expected_hash, otp_record.otp_hash)
    if not matches and otp_record.phone:
        matches = hmac.compare_digest(PasswordResetOTP.hash_otp(otp_record.phone, raw_otp), otp_record.otp_hash)
    if not matches and otp_record.email:
        matches = hmac.compare_digest(PasswordResetOTP.hash_otp(otp_record.email, raw_otp), otp_record.otp_hash)

    if not matches:
        otp_record.attempts += 1
        remaining = otp_record.max_attempts - otp_record.attempts
        db.commit()

        access_control_service.log_audit(
            db=db,
            action="PASSWORD_RESET_OTP_INCORRECT_ATTEMPT",
            user_id=otp_record.user_id,
            ip_address=client_ip,
            user_agent=user_agent,
            details=f"Incorrect OTP attempt ({otp_record.attempts}/{otp_record.max_attempts})"
        )

        if remaining <= 0:
            otp_record.is_used = True
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Too many incorrect attempts. This OTP has been invalidated. Please request a new code."
            )

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Incorrect verification code. {remaining} attempt(s) remaining."
        )

    # Verification Succeeded: Issue single-use URL-safe reset token
    reset_token = secrets.token_urlsafe(32)
    otp_record.is_verified = True
    otp_record.reset_token = reset_token
    # Extend lifespan by 10 minutes to complete password creation
    otp_record.expires_at = datetime.utcnow() + timedelta(minutes=10)
    db.commit()

    access_control_service.log_audit(
        db=db,
        action="PASSWORD_RESET_OTP_VERIFIED",
        user_id=otp_record.user_id,
        ip_address=client_ip,
        user_agent=user_agent,
        details=f"OTP verified successfully for {masked_target}. Reset token issued."
    )

    return ForgotPasswordVerifyOTPResponse(
        message="Verification successful. You may now create your new password.",
        reset_token=reset_token
    )


@router.post(
    "/forgot-password/reset-password",
    response_model=ForgotPasswordResetPasswordResponse,
    summary="Create New Password After OTP Verification & Invalidate All Sessions"
)
def reset_password_with_verified_otp(
    req: ForgotPasswordResetPassword,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """
    Sets a new password using the verified reset token.
    - Immediately invalidates all existing user login sessions by bumping token_version.
    - Logs password reset activity in audit trail.
    - Marks reset token as used.
    """
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")

    raw_input = (req.identifier or req.phone or "").strip()
    new_pwd = req.new_password.strip()

    if len(new_pwd) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be at least 6 characters long."
        )

    # Locate the verified reset session
    otp_record = db.query(PasswordResetOTP).filter(
        PasswordResetOTP.reset_token == req.reset_token,
        PasswordResetOTP.is_verified == True,
        PasswordResetOTP.is_used == False,
    ).first()

    if not otp_record or otp_record.is_expired():
        access_control_service.log_audit(
            db=db,
            action="PASSWORD_RESET_INVALID_TOKEN",
            ip_address=client_ip,
            user_agent=user_agent,
            details=f"Password reset attempted with invalid or expired reset token."
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset session is invalid or has expired. Please request a new verification code."
        )

    # Locate user account
    user = None
    if otp_record.user_id:
        user = db.query(User).filter(User.id == otp_record.user_id).first()
    if not user and otp_record.email:
        user = db.query(User).filter(User.email.ilike(otp_record.email)).first()
    if not user and otp_record.phone:
        variants = SMSService.get_phone_variants(otp_record.phone)
        user = db.query(User).filter(User.phone.in_(variants)).first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Associated user account was not found."
        )

    # 1. Update password
    user.hashed_password = hash_password(new_pwd)
    user.failed_login_attempts = 0
    user.login_locked_until = None

    # 2. IMMEDIATELY INVALIDATE ALL EXISTING LOGIN SESSIONS
    user.token_version += 1
    db.query(UserSession).filter(
        UserSession.user_id == user.id,
        UserSession.is_active == True
    ).update({
        UserSession.is_active: False,
        UserSession.revoked_at: datetime.utcnow(),
        UserSession.revoke_reason: "PASSWORD_RESET",
    })

    # 3. Mark reset token as used
    otp_record.is_used = True
    db.commit()

    # 4. Log security audit & notify user
    access_control_service.log_audit(
        db=db,
        action="PASSWORD_RESET_SUCCESSFUL",
        user_id=user.id,
        user_email=user.email,
        user_role=user.role,
        ip_address=client_ip,
        user_agent=user_agent,
        details=f"Password reset successfully via verified OTP. Token version incremented to {user.token_version} (all prior sessions revoked)."
    )
    EmailService.send_security_alert_email(
        to_email=user.email,
        recipient_name=user.full_name,
        alert_title="Password Reset Completed",
        alert_message="Your BandhSetu password was reset via OTP verification. All prior login sessions have been signed out.",
        ip_address=client_ip,
        device_info=UserSession.parse_device_label(user_agent),
        timestamp_ist=format_ist_datetime(),
    )

    return ForgotPasswordResetPasswordResponse(
        message="Password has been reset successfully. All existing login sessions have been invalidated. Please sign in with your new password."
    )


# =====================================================================
# SMTP Email Delivery Configuration Endpoints (100% Free Lifetime)
# =====================================================================

@router.get(
    "/smtp-config",
    response_model=SMTPConfigResponse,
    summary="Get SMTP Delivery Status and Public Configuration"
)
def get_smtp_config():
    """
    Returns active SMTP configuration and live delivery status.
    Passwords are never revealed over the wire.
    """
    is_cfg = EmailService.is_configured()
    user = settings.SMTP_USER or os.getenv("SMTP_USER")
    return SMTPConfigResponse(
        is_configured=is_cfg,
        smtp_host=settings.SMTP_HOST or os.getenv("SMTP_HOST", "smtp.gmail.com"),
        smtp_port=int(settings.SMTP_PORT or os.getenv("SMTP_PORT", 587)),
        smtp_user=user if is_cfg else None,
        smtp_from_email=settings.SMTP_FROM_EMAIL or os.getenv("SMTP_FROM_EMAIL", user),
        smtp_from_name=settings.SMTP_FROM_NAME or os.getenv("SMTP_FROM_NAME", "BandhSetu Security"),
        smtp_tls=bool(settings.SMTP_TLS),
        masked_user=EmailService.mask_email(user) if user else None,
        message="Live Gmail delivery is active." if is_cfg else "Demo mode: Google App Password not yet configured."
    )


@router.post(
    "/smtp-config",
    response_model=SMTPConfigResponse,
    summary="Configure & Verify Gmail SMTP Delivery (100% Free Lifetime)"
)
def configure_smtp(
    req: SMTPConfigRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """
    Allows user/admin to configure their Gmail SMTP App Password directly from the UI.
    - Validates connection against Gmail SMTP server (smtp.gmail.com:587)
    - Automatically strips whitespace and dashes from 16-character app passwords
    - Updates backend/.env and active in-memory settings
    - Enables 100% free lifetime OTP delivery to inboxes without restart
    """
    client_ip = request.client.host if request.client else "unknown"
    clean_user = req.smtp_user.strip().lower()

    if not clean_user or "@" not in clean_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please provide a valid Gmail or email address (e.g. jiya.vinchhi2412@gmail.com)."
        )

    clean_password = ""
    if req.smtp_password:
        clean_password = req.smtp_password.strip().replace(" ", "").replace("-", "")

    if not clean_password:
        # If password omitted, check if we already have one configured
        clean_password = settings.SMTP_PASSWORD or os.getenv("SMTP_PASSWORD") or ""

    if not clean_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter your 16-character Google App Password from https://myaccount.google.com/apppasswords"
        )

    smtp_host = req.smtp_host or "smtp.gmail.com"
    smtp_port = req.smtp_port or 587
    smtp_tls = req.smtp_tls if req.smtp_tls is not None else True
    from_name = req.smtp_from_name.strip() if req.smtp_from_name else "BandhSetu Security"
    from_email = req.smtp_from_email.strip() if req.smtp_from_email else clean_user

    # Test SMTP connection if requested
    if req.test_connection:
        try:
            EmailService.test_smtp_connection(
                smtp_user=clean_user,
                smtp_password=clean_password,
                smtp_host=smtp_host,
                smtp_port=smtp_port,
                smtp_tls=smtp_tls
            )
        except smtplib.SMTPAuthenticationError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Google authentication failed. Please make sure: "
                    "1. 2-Step Verification is ON in your Google Account. "
                    "2. You created an App Password at https://myaccount.google.com/apppasswords. "
                    "3. You pasted all 16 letters correctly."
                )
            )
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Could not connect to SMTP server ({smtp_host}:{smtp_port}): {str(e)}"
            )

    # Save to backend/.env and in-memory settings
    env_updates = {
        "SMTP_HOST": smtp_host,
        "SMTP_PORT": str(smtp_port),
        "SMTP_USER": clean_user,
        "SMTP_PASSWORD": clean_password,
        "SMTP_FROM_EMAIL": from_email,
        "SMTP_FROM_NAME": from_name,
        "SMTP_TLS": "True" if smtp_tls else "False",
    }
    EmailService.update_env_file(env_updates)

    access_control_service.log_audit(
        db=db,
        action="SMTP_CONFIG_UPDATED",
        ip_address=client_ip,
        details=f"Live SMTP email delivery configured for {EmailService.mask_email(clean_user)}."
    )

    return SMTPConfigResponse(
        is_configured=True,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_user=clean_user,
        smtp_from_email=from_email,
        smtp_from_name=from_name,
        smtp_tls=smtp_tls,
        masked_user=EmailService.mask_email(clean_user),
        message="Gmail SMTP verified & saved successfully! Real OTP emails will now arrive in your inbox."
    )


# =====================================================================
# User Invitations (With Expiration & Role Hierarchy)
# =====================================================================

@router.post("/invitations", response_model=UserInvitationResponse, status_code=status.HTTP_201_CREATED, summary="Invite a user to join company (Admin Only)")
def create_invitation(
    req: UserInvitationCreateRequest,
    request: Request,
    admin_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """
    Admins can invite users (Managers); Primary Admin can invite both Admins and Managers.
    Invitations expire automatically after `expires_in_hours` (default 48h).
    """
    target_role = (req.role or "manager").strip().lower()
    if target_role not in ("manager", "admin"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Role must be 'manager' or 'admin'.")

    if target_role == "admin" and not admin_user.is_primary_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the Primary Admin can invite new Admin users."
        )

    clean_email = req.email.strip().lower() if req.email and req.email.strip() else None
    clean_phone = SMSService.normalize_phone(req.phone.strip()) if req.phone and req.phone.strip() else None
    if not clean_email and not clean_phone:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please provide at least an email or mobile number.")

    # Check if user already exists
    if clean_email:
        if db.query(User).filter(User.email.ilike(clean_email)).first():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A user with this email already exists.")
    if clean_phone:
        if db.query(User).filter(User.phone == clean_phone).first():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A user with this mobile number already exists.")

    biz_id = admin_user.business_id or 1
    comp = db.query(Company).filter(Company.id == biz_id).first()

    raw_token = secrets.token_urlsafe(32)
    expires_hours = req.expires_in_hours or settings.INVITATION_EXPIRE_HOURS
    inv = UserInvitation(
        business_id=biz_id,
        invited_by_id=admin_user.id,
        email=clean_email,
        phone=clean_phone,
        full_name=req.full_name.strip(),
        role=target_role,
        access_start_time=req.access_start_time,
        access_end_time=req.access_end_time,
        token_hash=UserInvitation.hash_token(raw_token),
        status="Pending",
        expires_at=datetime.utcnow() + timedelta(hours=expires_hours),
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)

    if clean_email:
        EmailService.send_invitation_email(
            to_email=clean_email,
            recipient_name=inv.full_name,
            company_name=comp.name if comp else "BandhSetu Workshop",
            role=target_role,
            invite_token=raw_token,
            expires_hours=expires_hours,
        )

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="USER_INVITATION_SENT",
        user_id=admin_user.id,
        user_email=admin_user.email,
        user_role=admin_user.role,
        ip_address=client_ip,
        details=f"Invited {inv.full_name} ({clean_email or clean_phone}) as {target_role}. Expires in {expires_hours}h."
    )

    is_dev = settings.DEBUG or os.getenv("TESTING") == "1"
    resp = UserInvitationResponse.model_validate(inv)
    if is_dev:
        resp.dev_invite_token = raw_token
    return resp


@router.get("/invitations", response_model=List[UserInvitationResponse], summary="List company invitations (Admin Only)")
def list_invitations(
    admin_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Lists all invitations for the company and auto-marks expired pending invitations."""
    biz_id = admin_user.business_id or 1
    invs = db.query(UserInvitation).filter(
        UserInvitation.business_id == biz_id
    ).order_by(UserInvitation.id.desc()).all()

    changed = False
    for inv in invs:
        if inv.status == "Pending" and inv.is_expired():
            inv.status = "Expired"
            changed = True
    if changed:
        db.commit()
    return invs


@router.post("/invitations/{invite_id}/revoke", response_model=UserInvitationResponse, summary="Revoke a pending invitation (Admin Only)")
def revoke_invitation(
    invite_id: int,
    request: Request,
    admin_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Revokes an unused pending invitation."""
    biz_id = admin_user.business_id or 1
    inv = db.query(UserInvitation).filter(
        UserInvitation.id == invite_id,
        UserInvitation.business_id == biz_id
    ).first()
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found.")
    if inv.status != "Pending":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invitation is already {inv.status}.")

    inv.status = "Revoked"
    db.commit()
    db.refresh(inv)

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="USER_INVITATION_REVOKED",
        user_id=admin_user.id,
        user_email=admin_user.email,
        user_role=admin_user.role,
        ip_address=client_ip,
        details=f"Revoked invitation #{inv.id} for {inv.email or inv.phone}."
    )
    return inv


@router.get("/invitations/verify/{token}", response_model=UserInvitationVerifyResponse, summary="Verify invitation token validity")
def verify_invitation_token(
    token: str,
    db: Session = Depends(get_db),
):
    """Checks if an invitation token is valid and not expired."""
    inv = db.query(UserInvitation).filter(
        UserInvitation.token_hash == UserInvitation.hash_token(token)
    ).first()
    if not inv or inv.status != "Pending":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invitation link is invalid or has already been used/revoked.")
    if inv.is_expired():
        inv.status = "Expired"
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This invitation has expired. Please ask your administrator for a new invite.")

    comp = db.query(Company).filter(Company.id == inv.business_id).first()
    return UserInvitationVerifyResponse(
        valid=True,
        company_name=comp.name if comp else "BandhSetu Workshop",
        company_code=comp.code if comp else "COMP-0001",
        full_name=inv.full_name,
        role=inv.role,
        masked_email=EmailService.mask_email(inv.email) if inv.email else None,
        masked_phone=SMSService.mask_phone(inv.phone) if inv.phone else None,
        expires_at=inv.expires_at,
    )


@router.post("/invitations/accept", response_model=TokenResponse, status_code=status.HTTP_201_CREATED, summary="Accept expiring invitation & activate account")
def accept_invitation(
    req: UserInvitationAcceptRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """Accepts a valid non-expired invitation, sets password, marks invited contact verified, and activates the user."""
    inv = db.query(UserInvitation).filter(
        UserInvitation.token_hash == UserInvitation.hash_token(req.token)
    ).first()
    if not inv or inv.status != "Pending":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invitation is invalid, revoked, or already accepted.")
    if inv.is_expired():
        inv.status = "Expired"
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This invitation has expired. Please request a fresh invitation.")

    final_phone = inv.phone or (SMSService.normalize_phone(req.phone.strip()) if req.phone and req.phone.strip() else None)
    final_email = inv.email or (f"invited_{inv.id}_{secrets.token_hex(3)}@bandhsetu.local")

    if db.query(User).filter(User.email.ilike(final_email)).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="An account with this email already exists.")
    if final_phone and db.query(User).filter(User.phone == final_phone).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="An account with this phone already exists.")

    new_user = User(
        business_id=inv.business_id,
        is_primary_admin=False,
        authorized_by_id=inv.invited_by_id,
        email=final_email,
        phone=final_phone,
        full_name=inv.full_name,
        hashed_password=hash_password(req.password.strip()),
        role=inv.role,
        is_active=True,
        is_locked=False,
        is_email_verified=bool(inv.email),
        is_phone_verified=bool(inv.phone),
        access_start_time=inv.access_start_time if inv.role == "manager" else "00:00",
        access_end_time=inv.access_end_time if inv.role == "manager" else "23:59",
        token_version=1,
    )
    db.add(new_user)
    inv.status = "Accepted"
    inv.accepted_at = datetime.utcnow()
    db.commit()
    db.refresh(new_user)

    comp = db.query(Company).filter(Company.id == inv.business_id).first()
    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="USER_INVITATION_ACCEPTED",
        user_id=new_user.id,
        user_email=new_user.email,
        user_role=new_user.role,
        ip_address=client_ip,
        details=f"Accepted invitation #{inv.id} as {new_user.role} for {comp.name if comp else 'Workshop'}."
    )

    session_id = _create_user_session(db, new_user, request)
    token = create_access_token({
        "sub": str(new_user.id),
        "jti": session_id,
        "email": new_user.email,
        "role": new_user.role,
        "business_id": new_user.business_id,
        "company_name": comp.name if comp else "Vinchhi Bandhej",
        "company_code": comp.code if comp else "COMP-0001",
        "is_primary_admin": False,
        "token_version": new_user.token_version,
    })

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        role=new_user.role,
        user_id=new_user.id,
        full_name=new_user.full_name,
        email=new_user.email,
        phone=new_user.phone,
        business_id=new_user.business_id,
        company_name=comp.name if comp else "Vinchhi Bandhej",
        company_code=comp.code if comp else "COMP-0001",
        is_primary_admin=False,
        access_start_time=new_user.access_start_time,
        access_end_time=new_user.access_end_time,
        is_extended=False,
        extension_until=None,
        server_time_ist=format_ist_datetime(),
    )


# =====================================================================
# Account Activation: Email / Mobile OTP Verification
# =====================================================================

@router.post("/verify-contact/request-otp", response_model=ContactVerificationResponse, summary="Request OTP to verify email or mobile before activation")
def request_contact_verification_otp(
    req: ContactVerificationRequestOTP,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=10, window_seconds=60)),
):
    """Sends a 6-digit OTP to verify a user's email or mobile number before activating their account."""
    raw_input = req.identifier.strip()
    is_email = "@" in raw_input
    clean_id = raw_input.lower() if is_email else SMSService.normalize_phone(raw_input)
    phone_variants = SMSService.get_phone_variants(raw_input) if not is_email else []

    if is_email:
        user = db.query(User).filter(User.email.ilike(clean_id)).first()
    else:
        user = db.query(User).filter(User.phone.in_(phone_variants)).first()

    masked = EmailService.mask_email(clean_id) if is_email else SMSService.mask_phone(clean_id)
    if not user:
        PasswordResetOTP.hash_otp("dummy", "123456")
        return ContactVerificationResponse(
            message="If an account matches this contact, a 6-digit verification code has been sent.",
            verified=False,
            channel="email" if is_email else "sms",
            masked_recipient=masked,
        )

    fifteen_mins_ago = datetime.utcnow() - timedelta(minutes=15)
    recent = db.query(PasswordResetOTP).filter(
        PasswordResetOTP.user_id == user.id,
        PasswordResetOTP.purpose == "contact_verification",
        PasswordResetOTP.created_at >= fifteen_mins_ago,
    ).order_by(PasswordResetOTP.created_at.desc()).all()

    if len(recent) >= 3:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many verification OTP requests. Please wait 15 minutes before trying again."
        )
    if recent and (datetime.utcnow() - recent[0].created_at).total_seconds() < 60:
        wait_s = int(60 - (datetime.utcnow() - recent[0].created_at).total_seconds())
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {wait_s} seconds before requesting another verification code."
        )

    otp_code = f"{secrets.randbelow(900000) + 100000}"
    chosen_channel = req.channel if req.channel in ("email", "sms") else ("email" if is_email else "sms")
    otp_record = PasswordResetOTP(
        phone=user.phone or clean_id,
        email=user.email if chosen_channel == "email" else None,
        channel=chosen_channel,
        purpose="contact_verification",
        user_id=user.id,
        otp_hash=PasswordResetOTP.hash_otp(clean_id, otp_code),
        attempts=0,
        max_attempts=5,
        is_verified=False,
        is_used=False,
        expires_at=datetime.utcnow() + timedelta(minutes=5),
    )
    db.add(otp_record)
    db.commit()

    if chosen_channel == "email" and user.email:
        EmailService.send_otp_email(user.email, user.full_name, otp_code, purpose_label="account verification")
    elif user.phone:
        SMSService.send_otp(user.phone, otp_code)

    is_dev = settings.DEBUG or os.getenv("TESTING") == "1"
    return ContactVerificationResponse(
        message=f"Verification code sent to {masked}. Valid for 5 minutes.",
        verified=False,
        channel=chosen_channel,
        masked_recipient=masked,
        dev_otp=otp_code if is_dev else None,
    )


@router.post("/verify-contact/confirm", response_model=ContactVerificationResponse, summary="Confirm email or mobile OTP to verify & activate account")
def confirm_contact_verification_otp(
    req: ContactVerificationConfirmOTP,
    request: Request,
    db: Session = Depends(get_db),
    _rate_check: bool = Depends(rate_limit(max_requests=15, window_seconds=60)),
):
    """Verifies the 6-digit OTP and marks the user's email or phone as verified."""
    raw_input = req.identifier.strip()
    is_email = "@" in raw_input
    clean_id = raw_input.lower() if is_email else SMSService.normalize_phone(raw_input)
    phone_variants = SMSService.get_phone_variants(raw_input) if not is_email else []

    query = db.query(PasswordResetOTP).filter(
        PasswordResetOTP.purpose == "contact_verification",
        PasswordResetOTP.is_used == False,
    )
    if is_email:
        query = query.filter(PasswordResetOTP.email.ilike(clean_id))
    else:
        query = query.filter(or_(PasswordResetOTP.phone == clean_id, PasswordResetOTP.phone.in_(phone_variants)))
    otp_record = query.order_by(PasswordResetOTP.id.desc()).first()

    if not otp_record or otp_record.is_expired():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Verification code is invalid or expired.")
    if otp_record.attempts >= otp_record.max_attempts:
        otp_record.is_used = True
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Too many incorrect attempts. Please request a new code.")

    expected_hash = PasswordResetOTP.hash_otp(clean_id, req.otp.strip())
    if not hmac.compare_digest(expected_hash, otp_record.otp_hash):
        otp_record.attempts += 1
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Incorrect verification code.")

    user = db.query(User).filter(User.id == otp_record.user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

    if is_email or otp_record.channel == "email":
        user.is_email_verified = True
    else:
        user.is_phone_verified = True

    if user.lock_reason == "PENDING_VERIFICATION":
        if user.is_manager():
            user.lock_reason = "PENDING_APPROVAL"
        else:
            user.lock_reason = None
            user.is_active = True

    otp_record.is_verified = True
    otp_record.is_used = True
    db.commit()

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="CONTACT_VERIFIED",
        user_id=user.id,
        user_email=user.email,
        user_role=user.role,
        ip_address=client_ip,
        details=f"Verified {'email' if is_email else 'phone'} for account activation."
    )

    return ContactVerificationResponse(
        message="Contact verified successfully.",
        verified=True,
        is_active=user.is_active,
        channel=otp_record.channel,
    )


# =====================================================================
# Active Session Viewing, Inactivity Expiry & Revocation
# =====================================================================

@router.get("/sessions", response_model=List[UserSessionResponse], summary="View active sessions for current user")
def list_active_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Returns all active, non-expired sessions for the authenticated user."""
    now_utc = datetime.utcnow()
    inactivity_limit = timedelta(minutes=settings.SESSION_INACTIVITY_TIMEOUT_MINUTES)
    sessions = db.query(UserSession).filter(
        UserSession.user_id == current_user.id,
        UserSession.is_active == True,
    ).order_by(UserSession.last_activity_at.desc()).all()

    active_list = []
    dirty = False
    current_jti = getattr(current_user, "_current_session_id", None)
    for sess in sessions:
        if now_utc > sess.expires_at or (now_utc - sess.last_activity_at) > inactivity_limit:
            sess.is_active = False
            sess.revoked_at = now_utc
            sess.revoke_reason = "INACTIVITY_TIMEOUT"
            dirty = True
            continue
        item = UserSessionResponse.model_validate(sess)
        item.is_current = bool(current_jti and sess.session_id == current_jti)
        active_list.append(item)

    if dirty:
        db.commit()
    return active_list


@router.delete("/sessions/{session_id}", response_model=SessionRevokeResponse, summary="Revoke a specific active session")
def revoke_session(
    session_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Revokes a specific login session belonging to the authenticated user."""
    sess = db.query(UserSession).filter(
        UserSession.session_id == session_id,
        UserSession.user_id == current_user.id,
    ).first()
    if not sess:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")

    sess.is_active = False
    sess.revoked_at = datetime.utcnow()
    sess.revoke_reason = "REVOKED_BY_USER"
    db.commit()

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="SESSION_REVOKED",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role,
        ip_address=client_ip,
        details=f"User revoked session {session_id} ({sess.device_label})."
    )
    return SessionRevokeResponse(message="Session revoked successfully.", revoked_count=1)


@router.post("/sessions/revoke-others", response_model=SessionRevokeResponse, summary="Revoke all other active sessions")
def revoke_other_sessions(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Revokes all active sessions for the current user except the current session."""
    current_jti = getattr(current_user, "_current_session_id", None)
    query = db.query(UserSession).filter(
        UserSession.user_id == current_user.id,
        UserSession.is_active == True,
    )
    if current_jti:
        query = query.filter(UserSession.session_id != current_jti)

    count = query.update({
        UserSession.is_active: False,
        UserSession.revoked_at: datetime.utcnow(),
        UserSession.revoke_reason: "REVOKED_OTHER_SESSIONS",
    })
    db.commit()

    client_ip = request.client.host if request.client else "unknown"
    access_control_service.log_audit(
        db=db,
        action="OTHER_SESSIONS_REVOKED",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role,
        ip_address=client_ip,
        details=f"User revoked {count} other active session(s)."
    )
    return SessionRevokeResponse(message=f"Revoked {count} other active session(s).", revoked_count=count)


# =====================================================================
# Security Alerts Feed (Password Changes & Suspicious Logins)
# =====================================================================

@router.get("/security-alerts", response_model=List[SecurityAlertResponse], summary="View recent security alerts for current user")
def get_security_alerts(
    limit: int = 20,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Returns recent password changes, suspicious login alerts, and blocked role-escalation attempts."""
    alert_actions = [
        "PASSWORD_CHANGED",
        "PASSWORD_RESET_SUCCESSFUL",
        "SUSPICIOUS_LOGIN_DETECTED",
        "LOGIN_LOCKED_BRUTE_FORCE",
        "UNAUTHORIZED_ROLE_CHANGE_ATTEMPT",
        "SESSION_REVOKED",
        "OTHER_SESSIONS_REVOKED",
    ]
    logs = db.query(AuditLog).filter(
        AuditLog.user_id == current_user.id,
        AuditLog.action.in_(alert_actions),
    ).order_by(AuditLog.id.desc()).limit(limit).all()
    return logs


class EmailVerificationConfirmRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)


class ResendVerificationRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)


@router.post(
    "/verify-email",
    summary="Verify Email Address with Single-Use Token",
    dependencies=[Depends(rate_limit(max_requests=15, window_seconds=60))],
)
def verify_email_address(
    req: EmailVerificationConfirmRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    from app.services.email_verification_service import EmailVerificationService
    client_ip = request.client.host if request.client else "unknown"
    ok, message, meta = EmailVerificationService.verify_token(
        db,
        raw_token=req.token,
        client_ip=client_ip,
    )
    if not ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)
    return {
        "verified": True,
        "message": message,
        "user_type": meta.get("user_type") if meta else "company",
    }


@router.post(
    "/resend-verification",
    summary="Resend Email Verification Link (Anti-Enumeration & Cooldown Protected)",
    dependencies=[Depends(rate_limit(max_requests=5, window_seconds=300))],
)
def resend_verification_email(
    req: ResendVerificationRequest,
    db: Session = Depends(get_db),
):
    from app.models.platform_user import PlatformUser
    from app.services.email_verification_service import EmailVerificationService

    clean_email = (req.email or "").strip().lower()
    generic_msg = "If an unverified account exists for this email address, a verification link has been sent."
    if "@" not in clean_email:
        return {"message": generic_msg}

    company_user = db.query(User).filter(User.email.ilike(clean_email)).first()
    if company_user and not company_user.is_email_verified:
        if EmailVerificationService.check_resend_cooldown(db, user_type="company", user_id=company_user.id) is None:
            EmailVerificationService.issue_and_send_verification(
                db,
                user_type="company",
                user_id=company_user.id,
                email=company_user.email,
                full_name=company_user.full_name,
            )

    platform_user = db.query(PlatformUser).filter(PlatformUser.email.ilike(clean_email)).first()
    if platform_user and not platform_user.is_email_verified:
        if EmailVerificationService.check_resend_cooldown(db, user_type="platform", user_id=platform_user.id) is None:
            EmailVerificationService.issue_and_send_verification(
                db,
                user_type="platform",
                user_id=platform_user.id,
                email=platform_user.email,
                full_name=platform_user.full_name,
            )

    return {"message": generic_msg}



