import os
os.environ["TESTING"] = "1"

import pytest
from datetime import datetime
from fastapi import HTTPException, status
from sqlalchemy import text
from starlette.requests import Request

from app.database.session import SessionLocal, engine
from app.database.indexes import ensure_database_constraints
from app.models.user import User
from app.models.audit_log import AuditLog
from app.core.security import create_access_token
from app.core.rate_limiter import limiter
from app.api.deps import get_current_user
from app.api.v1.endpoints.auth import register_company, create_invitation, accept_invitation
from app.api.v1.endpoints.managers import delete_manager
from app.services.access_control_service import access_control_service
from app.schemas.auth import (
    CompanyRegisterRequest,
    UserInvitationCreateRequest,
    UserInvitationAcceptRequest,
)


def make_request():
    return Request({"type": "http", "client": ("127.0.0.1", 54000), "headers": []})


@pytest.fixture
def db_session():
    limiter.reset()
    ensure_database_constraints(engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _create_company_admin(db_session, tag: str):
    req = make_request()
    ts = datetime.now().strftime("%H%M%S%f")
    res = register_company(
        CompanyRegisterRequest(
            company_name=f"Stage2Co {tag} {ts}",
            legal_name=f"Stage2 Legal {tag}",
            full_name=f"Admin {tag}",
            email=f"s2_adm_{tag}_{ts}@test.com",
            phone=f"+9190{ts[:8]}",
            password="Password@123",
        ),
        req,
        db_session,
    )
    admin = db_session.query(User).filter(User.id == res.user_id).first()
    return admin, res


def test_jwt_mismatched_role_and_business_id_rejected(db_session):
    """Mismatched role or business_id claims in JWT must be rejected with 401."""
    admin, res = _create_company_admin(db_session, "claims")

    # 1. Valid token works
    user_ok = get_current_user(db=db_session, token=res.access_token)
    assert user_ok.id == admin.id

    # 2. Mismatched role claim -> 401
    bad_role_tok = create_access_token({
        "sub": str(admin.id),
        "role": "manager",
        "business_id": admin.business_id,
        "token_version": admin.token_version,
    })
    with pytest.raises(HTTPException) as exc_role:
        get_current_user(db=db_session, token=bad_role_tok)
    assert exc_role.value.status_code == status.HTTP_401_UNAUTHORIZED

    # 3. Mismatched business_id claim -> 401
    bad_biz_tok = create_access_token({
        "sub": str(admin.id),
        "role": admin.role,
        "business_id": (admin.business_id or 1) + 999,
        "token_version": admin.token_version,
    })
    with pytest.raises(HTTPException) as exc_biz:
        get_current_user(db=db_session, token=bad_biz_tok)
    assert exc_biz.value.status_code == status.HTTP_401_UNAUTHORIZED


def test_inactive_and_locked_accounts_rejected(db_session):
    """Inactive and locked accounts (including Admins) must be rejected on protected requests."""
    admin, res = _create_company_admin(db_session, "status")

    # Deactivate admin -> 401
    admin.is_active = False
    db_session.commit()
    with pytest.raises(HTTPException) as exc_inact:
        get_current_user(db=db_session, token=res.access_token)
    assert exc_inact.value.status_code == status.HTTP_401_UNAUTHORIZED

    # Reactivate but lock admin -> 401
    admin.is_active = True
    admin.is_locked = True
    db_session.commit()
    with pytest.raises(HTTPException) as exc_lock:
        get_current_user(db=db_session, token=res.access_token)
    assert exc_lock.value.status_code == status.HTTP_401_UNAUTHORIZED


def test_manager_deletion_preserves_audit_history_and_system_logs_separate(db_session):
    """Deleting a manager preserves their historical audit_logs, and business_id=0 logs stay separate."""
    admin, _ = _create_company_admin(db_session, "mgrdel")
    req = make_request()
    ts = datetime.now().strftime("%H%M%S%f")

    inv = create_invitation(
        UserInvitationCreateRequest(full_name="Temp Manager", email=f"tmpmgr_{ts}@test.com", role="manager"),
        req,
        admin,
        db_session,
    )
    mgr_tok = accept_invitation(
        UserInvitationAcceptRequest(token=inv.dev_invite_token, password="Password@123"),
        req,
        db_session,
    )
    mgr_id = mgr_tok.user_id

    # Verify manager has an audit log entry
    before_logs = db_session.query(AuditLog).filter(AuditLog.user_id == mgr_id).all()
    assert len(before_logs) >= 1

    # Delete manager
    delete_manager(mgr_id, req, admin, db_session)

    # Historical audit log entries MUST still exist
    after_logs = db_session.query(AuditLog).filter(AuditLog.user_id == mgr_id).all()
    assert len(after_logs) == len(before_logs)

    # System-level audit log with business_id=0 stays 0 (not coerced to 1)
    sys_log = access_control_service.log_audit(
        db=db_session,
        action="SYSTEM_EVENT_TEST",
        details="System-level test log",
        business_id=0,
    )
    assert sys_log.business_id == 0


def test_audit_logs_immutable_against_update_and_delete(db_session):
    """UPDATE and DELETE attempts on audit_logs must fail at the database level."""
    log = access_control_service.log_audit(
        db=db_session,
        action="IMMUTABLE_AUDIT_CHECK",
        details="Original immutable details",
        business_id=0,
    )

    with pytest.raises(Exception):
        db_session.execute(
            text("UPDATE audit_logs SET details = 'tampered' WHERE id = :id"),
            {"id": log.id},
        )
        db_session.commit()
    db_session.rollback()

    with pytest.raises(Exception):
        db_session.execute(
            text("DELETE FROM audit_logs WHERE id = :id"),
            {"id": log.id},
        )
        db_session.commit()
    db_session.rollback()
