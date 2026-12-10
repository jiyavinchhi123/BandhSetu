import os
os.environ["TESTING"] = "1"

import pytest
from datetime import datetime, timedelta
from fastapi import HTTPException, status
from starlette.requests import Request

from app.database.session import SessionLocal
from app.models.user import User
from app.models.user_session import UserSession
from app.models.user_invitation import UserInvitation
from app.models.audit_log import AuditLog
from app.core.security import hash_password, create_access_token
from app.core.rate_limiter import limiter
from app.api.deps import get_current_user, require_admin, require_primary_admin
from app.api.v1.endpoints.auth import (
    login,
    register_company,
    register_manager,
    update_me,
    create_invitation,
    list_invitations,
    revoke_invitation,
    verify_invitation_token,
    accept_invitation,
    request_contact_verification_otp,
    confirm_contact_verification_otp,
    list_active_sessions,
    revoke_session,
    revoke_other_sessions,
    get_security_alerts,
)
from app.schemas.auth import (
    CompanyRegisterRequest,
    LoginRequest,
    ManagerRegisterRequest,
    ProfileUpdateRequest,
    UserInvitationCreateRequest,
    UserInvitationAcceptRequest,
    ContactVerificationRequestOTP,
    ContactVerificationConfirmOTP,
)


def make_request(ip: str = "127.0.0.1", user_agent: str = "pytest-agent/1.0"):
    headers = [(b"user-agent", user_agent.encode("utf-8"))]
    return Request({"type": "http", "client": (ip, 51000), "headers": headers})


@pytest.fixture
def db_session():
    limiter.reset()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _create_test_company_and_admin(db_session, tag: str):
    req_http = make_request()
    ts = datetime.now().strftime("%H%M%S%f")
    reg_res = register_company(
        CompanyRegisterRequest(
            company_name=f"Protect Co {tag} {ts}",
            legal_name=f"Protect Legal {tag}",
            full_name=f"Primary {tag}",
            email=f"primary_{tag}_{ts}@test.com",
            phone=f"+9191{ts[:8]}",
            password="Password@123",
        ),
        req_http,
        db_session,
    )
    admin = db_session.query(User).filter(User.id == reg_res.user_id).first()
    return admin, reg_res


def test_rbac_primary_admin_admin_and_manager(db_session):
    """1 & 9: Role-based permissions for Primary Admin, Admin, and Manager, plus self-escalation block."""
    primary_admin, _ = _create_test_company_and_admin(db_session, "rbac")
    req_http = make_request()

    # Primary Admin passes all checks
    assert require_primary_admin(primary_admin).id == primary_admin.id
    assert require_admin(primary_admin).id == primary_admin.id

    # Create secondary Admin via invitation
    inv_admin = create_invitation(
        UserInvitationCreateRequest(
            full_name="Secondary Admin",
            email=f"sec_admin_{datetime.now().strftime('%H%M%S%f')}@test.com",
            role="admin",
        ),
        req_http,
        primary_admin,
        db_session,
    )
    sec_tok = accept_invitation(
        UserInvitationAcceptRequest(token=inv_admin.dev_invite_token, password="Password@123"),
        req_http,
        db_session,
    )
    sec_admin = db_session.query(User).filter(User.id == sec_tok.user_id).first()

    # Secondary Admin passes require_admin but NOT require_primary_admin
    assert require_admin(sec_admin).id == sec_admin.id
    with pytest.raises(HTTPException) as exc_pa:
        require_primary_admin(sec_admin)
    assert exc_pa.value.status_code == status.HTTP_403_FORBIDDEN

    # Secondary Admin CANNOT invite another Admin
    with pytest.raises(HTTPException) as exc_inv_admin:
        create_invitation(
            UserInvitationCreateRequest(
                full_name="Unauthorized Admin Invite",
                email=f"unauth_adm_{datetime.now().strftime('%H%M%S%f')}@test.com",
                role="admin",
            ),
            req_http,
            sec_admin,
            db_session,
        )
    assert exc_inv_admin.value.status_code == status.HTTP_403_FORBIDDEN

    # Create Manager via invitation
    inv_mgr = create_invitation(
        UserInvitationCreateRequest(
            full_name="Workshop Manager",
            email=f"mgr_{datetime.now().strftime('%H%M%S%f')}@test.com",
            role="manager",
            access_start_time="00:00",
            access_end_time="23:59",
        ),
        req_http,
        sec_admin,
        db_session,
    )
    mgr_tok = accept_invitation(
        UserInvitationAcceptRequest(token=inv_mgr.dev_invite_token, password="Password@123"),
        req_http,
        db_session,
    )
    mgr = db_session.query(User).filter(User.id == mgr_tok.user_id).first()

    # Manager fails require_admin
    with pytest.raises(HTTPException) as exc_mgr:
        require_admin(mgr)
    assert exc_mgr.value.status_code == status.HTTP_403_FORBIDDEN

    # 9: Manager CANNOT escalate their own role or admin status via PUT /auth/me
    with pytest.raises(HTTPException) as exc_esc:
        update_me(
            ProfileUpdateRequest(role="admin", is_primary_admin=True),
            req_http,
            mgr,
            db_session,
        )
    assert exc_esc.value.status_code == status.HTTP_403_FORBIDDEN
    esc_log = db_session.query(AuditLog).filter(
        AuditLog.user_id == mgr.id,
        AuditLog.action == "UNAUTHORIZED_ROLE_CHANGE_ATTEMPT",
    ).first()
    assert esc_log is not None


def test_invitations_expiration_and_revocation(db_session):
    """2: Admins can invite users; invitations must expire and can be revoked."""
    primary_admin, _ = _create_test_company_and_admin(db_session, "invite")
    req_http = make_request()

    # Create invitation that we manually backdate to expired
    inv = create_invitation(
        UserInvitationCreateRequest(
            full_name="Expired Invitee",
            email=f"expired_{datetime.now().strftime('%H%M%S%f')}@test.com",
            role="manager",
            expires_in_hours=24,
        ),
        req_http,
        primary_admin,
        db_session,
    )
    inv_row = db_session.query(UserInvitation).filter(UserInvitation.id == inv.id).first()
    inv_row.expires_at = datetime.utcnow() - timedelta(minutes=5)
    db_session.commit()

    # Verifying or accepting expired invitation must fail
    with pytest.raises(HTTPException) as exc_ver:
        verify_invitation_token(inv.dev_invite_token, db_session)
    assert exc_ver.value.status_code == status.HTTP_400_BAD_REQUEST
    assert "expired" in exc_ver.value.detail.lower()

    # List invitations auto-marks it Expired
    invs = list_invitations(primary_admin, db_session)
    found = [i for i in invs if i.id == inv.id][0]
    assert found.status == "Expired"

    # Create and revoke another invitation
    inv2 = create_invitation(
        UserInvitationCreateRequest(
            full_name="Revoked Invitee",
            email=f"revoked_{datetime.now().strftime('%H%M%S%f')}@test.com",
            role="manager",
        ),
        req_http,
        primary_admin,
        db_session,
    )
    revoked = revoke_invitation(inv2.id, req_http, primary_admin, db_session)
    assert revoked.status == "Revoked"

    with pytest.raises(HTTPException):
        accept_invitation(
            UserInvitationAcceptRequest(token=inv2.dev_invite_token, password="Password@123"),
            req_http,
            db_session,
        )


def test_contact_verification_before_activation(db_session):
    """3: Verify mobile number or email before activating an account."""
    req_http = make_request()
    ts = datetime.now().strftime("%H%M%S%f")
    mgr_email = f"verify_mgr_{ts}@test.com"
    mgr_phone = f"+9192{ts[:8]}"

    mgr = register_manager(
        ManagerRegisterRequest(
            full_name="Unverified Manager",
            phone=mgr_phone,
            email=mgr_email,
            password="Password@123",
        ),
        req_http,
        db_session,
    )
    assert mgr.is_email_verified is False
    assert mgr.is_phone_verified is False
    assert mgr.is_active is False

    # Login before verification is blocked with VERIFICATION_REQUIRED
    with pytest.raises(HTTPException) as exc_unv:
        login(LoginRequest(identifier=mgr_email, password="Password@123"), req_http, db_session)
    assert exc_unv.value.status_code == status.HTTP_403_FORBIDDEN
    assert exc_unv.value.detail["code"] == "VERIFICATION_REQUIRED"

    # Request and confirm email OTP
    otp_res = request_contact_verification_otp(
        ContactVerificationRequestOTP(identifier=mgr_email, channel="email"),
        req_http,
        db_session,
    )
    assert otp_res.dev_otp is not None

    conf_res = confirm_contact_verification_otp(
        ContactVerificationConfirmOTP(identifier=mgr_email, otp=otp_res.dev_otp),
        req_http,
        db_session,
    )
    assert conf_res.verified is True

    db_session.refresh(mgr)
    assert mgr.is_email_verified is True
    assert mgr.lock_reason == "PENDING_APPROVAL"


def test_brute_force_lockout_and_suspicious_login_notification(db_session):
    """5 & 8: Limit incorrect login attempts and notify users of suspicious logins & password changes."""
    admin, _ = _create_test_company_and_admin(db_session, "brute")
    req_ip1 = make_request(ip="10.0.0.1", user_agent="Chrome/120 Windows")

    # Successful login from IP1 sets baseline
    login(LoginRequest(identifier=admin.email, password="Password@123"), req_ip1, db_session)

    # 5 consecutive incorrect attempts trigger temporary lockout
    for i in range(4):
        with pytest.raises(HTTPException) as exc_bad:
            login(LoginRequest(identifier=admin.email, password="WrongPassword"), req_ip1, db_session)
        assert exc_bad.value.status_code == status.HTTP_401_UNAUTHORIZED

    with pytest.raises(HTTPException) as exc_lock:
        login(LoginRequest(identifier=admin.email, password="WrongPassword"), req_ip1, db_session)
    assert exc_lock.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS

    # Even with correct password during lockout, login is blocked
    with pytest.raises(HTTPException) as exc_still_locked:
        login(LoginRequest(identifier=admin.email, password="Password@123"), req_ip1, db_session)
    assert exc_still_locked.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS

    # Clear lockout timer to simulate cooldown elapsed, then login from NEW IP/device
    admin.login_locked_until = datetime.utcnow() - timedelta(minutes=1)
    db_session.commit()

    req_ip2 = make_request(ip="203.0.113.55", user_agent="Firefox/125 Linux")
    login(LoginRequest(identifier=admin.email, password="Password@123"), req_ip2, db_session)

    # Password change via update_me triggers PASSWORD_CHANGED alert
    update_me(
        ProfileUpdateRequest(old_password="Password@123", password="NewPassword@456"),
        req_ip2,
        admin,
        db_session,
    )

    alerts = get_security_alerts(20, admin, db_session)
    alert_actions = [a.action for a in alerts]
    assert "LOGIN_LOCKED_BRUTE_FORCE" in alert_actions
    assert "SUSPICIOUS_LOGIN_DETECTED" in alert_actions
    assert "PASSWORD_CHANGED" in alert_actions


def test_session_inactivity_expiry_and_revocation(db_session):
    """6 & 7: Automatically expire inactive sessions and allow users to view and revoke active sessions."""
    admin, reg_res = _create_test_company_and_admin(db_session, "sess")
    req_a = make_request(ip="192.168.1.10", user_agent="Chrome/120 Windows")
    req_b = make_request(ip="192.168.1.20", user_agent="Safari/17 iPhone")

    tok_a = login(LoginRequest(identifier=admin.email, password="Password@123"), req_a, db_session)
    tok_b = login(LoginRequest(identifier=admin.email, password="Password@123"), req_b, db_session)

    # Authenticate as Session A
    user_a = get_current_user(db=db_session, token=tok_a.access_token)
    sessions = list_active_sessions(user_a, db_session)
    assert len(sessions) >= 2
    assert any(s.is_current for s in sessions)

    # Revoke Session B from Session A
    other_sessions = [s for s in sessions if not s.is_current]
    assert len(other_sessions) >= 1
    target_sid = other_sessions[0].session_id
    rev_res = revoke_session(target_sid, req_a, user_a, db_session)
    assert rev_res.revoked_count == 1

    # Token B is now rejected immediately
    with pytest.raises(HTTPException) as exc_rev:
        get_current_user(db=db_session, token=tok_b.access_token)
    assert exc_rev.value.status_code == status.HTTP_401_UNAUTHORIZED

    # Simulate inactivity timeout (> 30 mins) on Session A
    current_sid = getattr(user_a, "_current_session_id")
    sess_a_row = db_session.query(UserSession).filter(UserSession.session_id == current_sid).first()
    sess_a_row.last_activity_at = datetime.utcnow() - timedelta(minutes=45)
    db_session.commit()

    # Token A is automatically expired due to inactivity
    with pytest.raises(HTTPException) as exc_inact:
        get_current_user(db=db_session, token=tok_a.access_token)
    assert exc_inact.value.status_code == status.HTTP_401_UNAUTHORIZED
    assert "inactivity" in exc_inact.value.detail.lower()

    db_session.refresh(sess_a_row)
    assert sess_a_row.is_active is False
    assert sess_a_row.revoke_reason == "INACTIVITY_TIMEOUT"
