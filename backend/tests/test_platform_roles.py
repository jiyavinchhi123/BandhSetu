import os
os.environ["TESTING"] = "1"

import pytest
from datetime import datetime, timedelta
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.database.session import SessionLocal, Base
from app.core.rate_limiter import limiter
from app.core.security import hash_password
from app.cli.bootstrap_platform_owner import bootstrap_platform_owner
from app.models.platform_user import PlatformUser, PLATFORM_OWNER_ROLE, PLATFORM_DEVELOPER_ROLE
from app.models.platform_mfa_challenge import PlatformMfaChallenge
from app.models.platform_invitation import PlatformInvitation
from app.models.audit_log import AuditLog


@pytest.fixture
def db_session():
    limiter.reset()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _ensure_test_owner(db_session):
    email = "test_plat_owner@bandhsetu.internal"
    owner = db_session.query(PlatformUser).filter(PlatformUser.email == email).first()
    if not owner:
        owner = PlatformUser(
            email=email,
            full_name="Test Platform Owner",
            hashed_password=hash_password("OwnerStrong@123"),
            role=PLATFORM_OWNER_ROLE,
            permissions_json='["*"]',
            is_active=True,
            is_locked=False,
            token_version=1,
        )
        db_session.add(owner)
        db_session.commit()
        db_session.refresh(owner)
    else:
        owner.hashed_password = hash_password("OwnerStrong@123")
        owner.is_active = True
        owner.is_locked = False
        owner.failed_login_attempts = 0
        owner.login_locked_until = None
        db_session.commit()
    return owner


def test_bootstrap_platform_owner_idempotent():
    """CLI bootstrap creates the first PLATFORM_OWNER and aborts if an owner already exists."""
    mem_engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=mem_engine)
    MemSession = sessionmaker(bind=mem_engine)
    mem_db = MemSession()
    try:
        owner = bootstrap_platform_owner(
            mem_db,
            email="first_owner@bandhsetu.internal",
            full_name="First Owner",
            password="VeryStrongOwnerPassword@123",
        )
        assert owner.role == PLATFORM_OWNER_ROLE
        assert owner.is_active is True

        # Second bootstrap attempt MUST abort
        with pytest.raises(RuntimeError, match="already exists"):
            bootstrap_platform_owner(
                mem_db,
                email="second_owner@bandhsetu.internal",
                full_name="Second Owner",
                password="AnotherStrongPassword@123",
            )
    finally:
        mem_db.close()
        mem_engine.dispose()


def test_platform_mandatory_mfa_and_cross_scope_isolation(db_session):
    """Mandatory MFA before platform JWT + strict cross-scope isolation between platform & tenant APIs."""
    owner = _ensure_test_owner(db_session)

    with TestClient(app) as client:
        # 1. Step 1 login returns MFA challenge ONLY (no access_token)
        login_res = client.post(
            "/api/v1/platform/auth/login",
            json={"email": owner.email, "password": "OwnerStrong@123"},
        )
        assert login_res.status_code == 200
        ch = login_res.json()
        assert ch["mfa_required"] is True
        assert "access_token" not in ch
        assert ch["dev_mfa_code"] is not None

        # 2. Wrong MFA code is rejected
        bad_mfa = client.post(
            "/api/v1/platform/auth/verify-mfa",
            json={"challenge_token": ch["challenge_token"], "code": "000000"},
        )
        assert bad_mfa.status_code == 401

        # 3. Valid MFA code issues platform-scoped JWT
        ok_mfa = client.post(
            "/api/v1/platform/auth/verify-mfa",
            json={"challenge_token": ch["challenge_token"], "code": ch["dev_mfa_code"]},
        )
        assert ok_mfa.status_code == 200
        tok_data = ok_mfa.json()
        assert tok_data["scope"] == "platform"
        owner_token = tok_data["access_token"]

        # 4. Challenge is single-use (replay fails)
        replay_mfa = client.post(
            "/api/v1/platform/auth/verify-mfa",
            json={"challenge_token": ch["challenge_token"], "code": ch["dev_mfa_code"]},
        )
        assert replay_mfa.status_code == 401

        # 5. Platform token CANNOT access company business data (even if tampering company/worker IDs)
        res_workers = client.get("/api/v1/workers/", headers={"Authorization": f"Bearer {owner_token}"})
        assert res_workers.status_code == 403

        res_company = client.get("/api/v1/company/my-company", headers={"Authorization": f"Bearer {owner_token}"})
        assert res_company.status_code == 403

        res_ledger = client.get("/api/v1/payments/ledger/1", headers={"Authorization": f"Bearer {owner_token}"})
        assert res_ledger.status_code == 403

        # 6. Company Admin token CANNOT access platform endpoints
        comp_login = client.post(
            "/api/v1/auth/login",
            json={"company_name": "Vinchhi Bandhej", "identifier": "dev.vinchhi@gmail.com", "password": "admin@123"},
        )
        assert comp_login.status_code == 200
        comp_token = comp_login.json()["access_token"]

        res_plat_users = client.get("/api/v1/platform/users", headers={"Authorization": f"Bearer {comp_token}"})
        assert res_plat_users.status_code in (401, 403)

        res_plat_logs = client.get("/api/v1/platform/audit-logs", headers={"Authorization": f"Bearer {comp_token}"})
        assert res_plat_logs.status_code in (401, 403)


def test_platform_invitations_and_developer_permission_boundaries(db_session):
    """Owner invites Developer with scoped permissions; Developer is blocked from Owner-only & ungranted routes."""
    owner = _ensure_test_owner(db_session)
    ts = datetime.now().strftime("%H%M%S%f")
    dev_email = f"plat_dev_{ts}@bandhsetu.internal"

    with TestClient(app) as client:
        # Owner logs in via MFA
        ch = client.post(
            "/api/v1/platform/auth/login",
            json={"email": owner.email, "password": "OwnerStrong@123"},
        ).json()
        owner_token = client.post(
            "/api/v1/platform/auth/verify-mfa",
            json={"challenge_token": ch["challenge_token"], "code": ch["dev_mfa_code"]},
        ).json()["access_token"]

        # 1. Owner invites PLATFORM_DEVELOPER with ONLY health:read & companies:metadata (NO backups:verify, NO logs:read)
        inv_res = client.post(
            "/api/v1/platform/invitations",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={
                "email": dev_email,
                "full_name": "Scoped Developer",
                "role": PLATFORM_DEVELOPER_ROLE,
                "permissions": ["health:read", "companies:metadata"],
                "expires_in_hours": 24,
            },
        )
        assert inv_res.status_code == 201
        inv_data = inv_res.json()
        raw_inv_token = inv_data["dev_invite_token"]

        # 2. Developer accepts invitation
        acc_res = client.post(
            "/api/v1/platform/invitations/accept",
            json={"token": raw_inv_token, "password": "DevStrongPass@123"},
        )
        assert acc_res.status_code == 201
        assert acc_res.json()["role"] == PLATFORM_DEVELOPER_ROLE

        # Invitation is single-use
        acc_replay = client.post(
            "/api/v1/platform/invitations/accept",
            json={"token": raw_inv_token, "password": "DevStrongPass@123"},
        )
        assert acc_replay.status_code == 400

        # 3. Developer logs in via mandatory MFA
        dev_ch = client.post(
            "/api/v1/platform/auth/login",
            json={"email": dev_email, "password": "DevStrongPass@123"},
        ).json()
        dev_token = client.post(
            "/api/v1/platform/auth/verify-mfa",
            json={"challenge_token": dev_ch["challenge_token"], "code": dev_ch["dev_mfa_code"]},
        ).json()["access_token"]

        # 4. Developer CAN access granted permissions (health:read, companies:metadata)
        assert client.get("/api/v1/health/db", headers={"Authorization": f"Bearer {dev_token}"}).status_code == 200
        assert client.get("/api/v1/platform/companies/metadata", headers={"Authorization": f"Bearer {dev_token}"}).status_code == 200

        # 5. Developer CANNOT access ungranted permissions (logs:read) or Owner-only routes
        assert client.get("/api/v1/platform/audit-logs", headers={"Authorization": f"Bearer {dev_token}"}).status_code == 403
        assert client.get("/api/v1/platform/users", headers={"Authorization": f"Bearer {dev_token}"}).status_code == 403
        assert client.post("/api/v1/health/db/backup/trigger", headers={"Authorization": f"Bearer {dev_token}"}).status_code == 403

        # 6. Platform audit logs are recorded under business_id=0
        owner_logs = client.get("/api/v1/platform/audit-logs", headers={"Authorization": f"Bearer {owner_token}"}).json()
        actions = [l["action"] for l in owner_logs]
        assert "PLATFORM_INVITATION_CREATED" in actions
        assert "PLATFORM_INVITATION_ACCEPTED" in actions
        assert "PLATFORM_LOGIN_SUCCESS" in actions
