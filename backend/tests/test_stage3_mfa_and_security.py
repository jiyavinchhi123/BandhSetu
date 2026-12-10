import os
os.environ["TESTING"] = "1"

import pytest
from datetime import datetime, timedelta
from fastapi import HTTPException, status
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.main import app, validate_production_security
from app.core.config import settings
from app.database.session import SessionLocal, engine
from app.database.indexes import ensure_database_indexes
from app.models.user import User
from app.models.mfa_challenge import MfaChallenge
from app.core.rate_limiter import limiter
from app.api.v1.endpoints.auth import (
    register_company,
    login,
    verify_login_mfa,
    toggle_mfa,
)
from app.schemas.auth import (
    CompanyRegisterRequest,
    LoginRequest,
    MfaVerifyRequest,
    MfaToggleRequest,
)


def make_request():
    return Request({"type": "http", "client": ("127.0.0.1", 55000), "headers": []})


@pytest.fixture
def db_session():
    limiter.reset()
    ensure_database_indexes(engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def test_legacy_reset_removed_and_query_token_rejected():
    """Stage 1/4: Legacy /auth/reset-password must not exist, and ?token= query param must be rejected."""
    with TestClient(app) as client:
        res_legacy = client.post(
            "/api/v1/auth/reset-password",
            json={"identifier": "admin@bandhej.com", "new_password": "Hacked@123"},
        )
        assert res_legacy.status_code in (404, 405, 410)

        res_qtok = client.get("/api/v1/auth/me?token=fake.jwt.token")
        assert res_qtok.status_code == 401

        res_health_db = client.get("/api/v1/health/db")
        assert res_health_db.status_code == 401


def test_production_startup_rejects_default_jwt_secret(monkeypatch):
    """Production startup must fail if JWT_SECRET_KEY is still the default placeholder."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "bandhej-super-secret-key-change-in-production-min32chars")
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        validate_production_security()


def test_cross_company_admin_blocked_from_system_backups(db_session):
    """Regular tenant Admins (company_id != 1) must be blocked from system-wide /health/db and backup endpoints."""
    req = make_request()
    ts = datetime.now().strftime("%H%M%S%f")
    reg_res = register_company(
        CompanyRegisterRequest(
            company_name=f"TenantBackupTest {ts}",
            legal_name="Tenant Legal",
            full_name="Tenant Admin",
            email=f"tadm_{ts}@test.com",
            phone=f"+9194{ts[:8]}",
            password="Password@123",
        ),
        req,
        db_session,
    )
    with TestClient(app) as client:
        res = client.get(
            "/api/v1/health/db",
            headers={"Authorization": f"Bearer {reg_res.access_token}"},
        )
        assert res.status_code in (401, 403)

        res_bkp = client.post(
            "/api/v1/health/db/backup/trigger",
            headers={"Authorization": f"Bearer {reg_res.access_token}"},
        )
        assert res_bkp.status_code in (401, 403)


def test_mfa_challenge_expiry_attempt_limit_single_use_and_success(db_session):
    """Stage 3/4: Dedicated MFA challenge enforces no pre-MFA JWT, expiry, attempt limit, and single-use."""
    req = make_request()
    ts = datetime.now().strftime("%H%M%S%f")
    reg_res = register_company(
        CompanyRegisterRequest(
            company_name=f"MfaTestCo {ts}",
            legal_name="MFA Legal",
            full_name="MFA Admin",
            email=f"mfa_{ts}@test.com",
            phone=f"+9195{ts[:8]}",
            password="Password@123",
        ),
        req,
        db_session,
    )
    admin = db_session.query(User).filter(User.id == reg_res.user_id).first()

    # Enable MFA
    toggle_res = toggle_mfa(MfaToggleRequest(enabled=True, password="Password@123"), req, admin, db_session)
    assert toggle_res["mfa_enabled"] is True

    # 1. Login returns MFA challenge, NOT access_token
    ch1 = login(LoginRequest(identifier=admin.email, password="Password@123"), req, db_session)
    assert ch1.mfa_required is True
    assert not hasattr(ch1, "access_token")
    assert ch1.dev_mfa_code is not None

    # 2. Wrong codes increment attempts and lock after 5 failures
    for _ in range(5):
        with pytest.raises(HTTPException) as exc_bad:
            verify_login_mfa(MfaVerifyRequest(challenge_token=ch1.challenge_token, code="000000"), req, db_session)
        assert exc_bad.value.status_code == status.HTTP_401_UNAUTHORIZED

    with pytest.raises(HTTPException) as exc_locked:
        verify_login_mfa(MfaVerifyRequest(challenge_token=ch1.challenge_token, code=ch1.dev_mfa_code), req, db_session)
    assert exc_locked.value.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_429_TOO_MANY_REQUESTS)

    # 3. Expired challenge is rejected
    ch2 = login(LoginRequest(identifier=admin.email, password="Password@123"), req, db_session)
    row2 = db_session.query(MfaChallenge).filter(MfaChallenge.challenge_token == ch2.challenge_token).first()
    row2.expires_at = datetime.utcnow() - timedelta(seconds=5)
    db_session.commit()
    with pytest.raises(HTTPException) as exc_exp:
        verify_login_mfa(MfaVerifyRequest(challenge_token=ch2.challenge_token, code=ch2.dev_mfa_code), req, db_session)
    assert exc_exp.value.status_code == status.HTTP_401_UNAUTHORIZED

    # 4. Valid code issues TokenResponse and is strictly single-use
    ch3 = login(LoginRequest(identifier=admin.email, password="Password@123"), req, db_session)
    tok_res = verify_login_mfa(MfaVerifyRequest(challenge_token=ch3.challenge_token, code=ch3.dev_mfa_code), req, db_session)
    assert tok_res.access_token is not None
    assert tok_res.user_id == admin.id

    # Replaying same challenge_token fails
    with pytest.raises(HTTPException) as exc_replay:
        verify_login_mfa(MfaVerifyRequest(challenge_token=ch3.challenge_token, code=ch3.dev_mfa_code), req, db_session)
    assert exc_replay.value.status_code == status.HTTP_401_UNAUTHORIZED
