import os
os.environ["TESTING"] = "1"

import json
import pytest
from datetime import datetime
from fastapi.testclient import TestClient

from app.main import app
from app.database.session import SessionLocal
from app.core.rate_limiter import limiter
from app.core.security import hash_password
from app.models.platform_user import PlatformUser, PLATFORM_OWNER_ROLE, PLATFORM_DEVELOPER_ROLE


@pytest.fixture
def db_session():
    limiter.reset()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _login_platform_user(client: TestClient, db_session, email: str, role: str, perms: list[str]):
    user = db_session.query(PlatformUser).filter(PlatformUser.email == email).first()
    if not user:
        user = PlatformUser(
            email=email,
            full_name=f"Test {role}",
            hashed_password=hash_password("StrongPlat@123"),
            role=role,
            permissions_json=json.dumps(perms),
            is_active=True,
            is_locked=False,
            token_version=1,
        )
        db_session.add(user)
        db_session.commit()
    else:
        user.role = role
        user.permissions_json = json.dumps(perms)
        user.hashed_password = hash_password("StrongPlat@123")
        user.is_active = True
        user.is_locked = False
        user.failed_login_attempts = 0
        user.login_locked_until = None
        db_session.commit()

    ch = client.post(
        "/api/v1/platform/auth/login",
        json={"email": email, "password": "StrongPlat@123"},
    ).json()
    tok = client.post(
        "/api/v1/platform/auth/verify-mfa",
        json={"challenge_token": ch["challenge_token"], "code": ch["dev_mfa_code"]},
    ).json()["access_token"]
    return tok


def test_owner_and_scoped_developer_dashboard_permissions(db_session):
    """Owner accesses all telemetry; Developer accesses only explicitly granted sections."""
    ts = datetime.now().strftime("%H%M%S%f")
    with TestClient(app) as client:
        owner_tok = _login_platform_user(
            client, db_session, f"dash_owner_{ts}@bandhsetu.internal", PLATFORM_OWNER_ROLE, ["*"]
        )
        dev_tok = _login_platform_user(
            client, db_session, f"dash_dev_{ts}@bandhsetu.internal", PLATFORM_DEVELOPER_ROLE, ["health:read"]
        )

        # 1. Owner accesses all 7 sections
        for ep in (
            "/api/v1/platform/telemetry/overview",
            "/api/v1/platform/telemetry/health",
            "/api/v1/platform/telemetry/performance",
            "/api/v1/platform/telemetry/errors",
            "/api/v1/platform/telemetry/usage",
            "/api/v1/platform/companies/metadata",
            "/api/v1/platform/audit-logs",
        ):
            r = client.get(ep, headers={"Authorization": f"Bearer {owner_tok}"})
            assert r.status_code == 200, f"Owner failed on {ep}: {r.text}"

        # 2. Scoped Developer (health:read only) accesses overview, health, performance
        for ep in (
            "/api/v1/platform/telemetry/overview",
            "/api/v1/platform/telemetry/health",
            "/api/v1/platform/telemetry/performance",
        ):
            r = client.get(ep, headers={"Authorization": f"Bearer {dev_tok}"})
            assert r.status_code == 200, f"Developer failed on granted {ep}: {r.text}"

        # 3. Scoped Developer is BLOCKED (403) from logs:read & companies:metadata sections
        for ep in (
            "/api/v1/platform/telemetry/errors",
            "/api/v1/platform/telemetry/usage",
            "/api/v1/platform/companies/metadata",
            "/api/v1/platform/audit-logs",
        ):
            r = client.get(ep, headers={"Authorization": f"Bearer {dev_tok}"})
            assert r.status_code == 403, f"Developer should be blocked on {ep}, got {r.status_code}"


def test_company_admin_blocked_and_no_pii_or_secrets_in_telemetry(db_session):
    """Company Admin cannot access /platform/telemetry/* and responses contain no secrets or artisan PII."""
    ts = datetime.now().strftime("%H%M%S%f")
    with TestClient(app) as client:
        comp_login = client.post(
            "/api/v1/auth/login",
            json={"company_name": "Vinchhi Bandhej", "identifier": "dev.vinchhi@gmail.com", "password": "admin@123"},
        )
        assert comp_login.status_code == 200
        comp_tok = comp_login.json()["access_token"]

        for ep in (
            "/api/v1/platform/telemetry/overview",
            "/api/v1/platform/telemetry/health",
            "/api/v1/platform/telemetry/performance",
            "/api/v1/platform/telemetry/errors",
            "/api/v1/platform/telemetry/usage",
        ):
            r = client.get(ep, headers={"Authorization": f"Bearer {comp_tok}"})
            assert r.status_code in (401, 403)

        # Verify Owner telemetry responses do not expose artisan PII or DB secrets
        owner_tok = _login_platform_user(
            client, db_session, f"dash_pii_{ts}@bandhsetu.internal", PLATFORM_OWNER_ROLE, ["*"]
        )
        health_body = client.get(
            "/api/v1/platform/telemetry/health",
            headers={"Authorization": f"Bearer {owner_tok}"},
        ).text
        assert "bandhej-super-secret-key" not in health_body
        assert "sqlite:///" not in health_body
        assert "postgresql://" not in health_body

        comp_meta_body = client.get(
            "/api/v1/platform/companies/metadata",
            headers={"Authorization": f"Bearer {owner_tok}"},
        ).text
        assert "Simaben" not in comp_meta_body
        assert "payable_balance" not in comp_meta_body
