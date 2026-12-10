import os

os.environ["TESTING"] = "1"

import json
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.rate_limiter import limiter
from app.core.security import hash_password
from app.database.session import SessionLocal
from app.main import app
from app.models.audit_log import AuditLog
from app.models.company import Company
from app.models.platform_session import PlatformSession
from app.models.platform_user import PLATFORM_DEVELOPER_ROLE, PLATFORM_OWNER_ROLE, PlatformUser
from app.models.user import User


@pytest.fixture
def db_session():
    limiter.reset()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _login_platform(client: TestClient, db_session, email: str, role: str, perms: list[str]) -> tuple[int, str]:
    user = db_session.query(PlatformUser).filter(PlatformUser.email == email).first()
    if not user:
        user = PlatformUser(
            email=email,
            full_name=f"Stage4 {role}",
            hashed_password=hash_password("StrongPlat@123"),
            role=role,
            permissions_json=json.dumps(perms),
            is_active=True,
            is_locked=False,
            token_version=1,
        )
        db_session.add(user)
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
    return user.id, tok


def test_company_directory_saas_overview_and_suspension_revokes_existing_sessions(db_session):
    ts = datetime.now().strftime("%H%M%S%f")
    comp = Company(
        code=f"COMP-{ts[-6:]}",
        name=f"Stage4 Textiles {ts}",
        status="Active",
        is_deleted=False,
    )
    db_session.add(comp)
    db_session.commit()
    db_session.refresh(comp)

    tenant_email = f"admin_{ts}@stage4.com"
    tenant_user = User(
        business_id=comp.id,
        full_name="Tenant Admin",
        email=tenant_email,
        hashed_password=hash_password("TenantPass@123"),
        role="admin",
        is_primary_admin=True,
        is_active=True,
        is_locked=False,
        is_email_verified=True,
        token_version=1,
    )
    db_session.add(tenant_user)
    db_session.commit()

    with TestClient(app) as client:
        # Log in tenant user to create an active UserSession
        t_login = client.post(
            "/api/v1/auth/login",
            json={"company_name": comp.name, "identifier": tenant_email, "password": "TenantPass@123"},
        )
        assert t_login.status_code == 200
        tenant_tok = t_login.json()["access_token"]

        # Verify tenant session works before suspension
        assert (
            client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tenant_tok}"}).status_code
            == 200
        )

        # Tenant Admin must be blocked from Stage 4 platform endpoints
        assert (
            client.get(
                "/api/v1/platform/companies/directory",
                headers={"Authorization": f"Bearer {tenant_tok}"},
            ).status_code
            in (401, 403)
        )

        _, owner_tok = _login_platform(
            client, db_session, f"s4_owner_{ts}@bandhsetu.com", PLATFORM_OWNER_ROLE, []
        )
        _, dev_meta_tok = _login_platform(
            client,
            db_session,
            f"s4_dev_meta_{ts}@bandhsetu.com",
            PLATFORM_DEVELOPER_ROLE,
            ["companies:metadata"],
        )

        # SaaS Overview separates registered vs active users and has no fabricated subscriptions
        ov = client.get(
            "/api/v1/platform/telemetry/saas-overview",
            headers={"Authorization": f"Bearer {dev_meta_tok}"},
        )
        assert ov.status_code == 200
        ov_data = ov.json()
        assert ov_data["total_companies"] >= 1
        assert ov_data["total_registered_users"] >= 1
        assert ov_data["subscription_metrics"] is None

        # Paginated & searchable directory returns metadata only (no artisan/ledger fields)
        d_res = client.get(
            f"/api/v1/platform/companies/directory?search={comp.code}&page=1&page_size=10",
            headers={"Authorization": f"Bearer {dev_meta_tok}"},
        )
        assert d_res.status_code == 200
        d_json = d_res.json()
        assert d_json["total"] == 1
        row = d_json["items"][0]
        assert row["code"] == comp.code
        assert "workers" not in row
        assert "ledger" not in row

        # Developer cannot suspend company (Owner-only)
        assert (
            client.post(
                f"/api/v1/platform/companies/{comp.id}/suspend",
                json={"reason": "Non-payment test", "confirm_password": "StrongPlat@123"},
                headers={"Authorization": f"Bearer {dev_meta_tok}"},
            ).status_code
            == 403
        )

        # Wrong password fails suspension
        assert (
            client.post(
                f"/api/v1/platform/companies/{comp.id}/suspend",
                json={"reason": "Maintenance hold", "confirm_password": "WrongPassword!"},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 401
        )

        # Owner suspends company with valid reason + password
        s_res = client.post(
            f"/api/v1/platform/companies/{comp.id}/suspend",
            json={"reason": "Security audit hold", "confirm_password": "StrongPlat@123"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert s_res.status_code == 200
        assert s_res.json()["status"].upper() == "SUSPENDED"

        # Existing tenant session is immediately rejected
        blocked = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tenant_tok}"})
        assert blocked.status_code in (401, 403)

        # Owner reactivates company and tenant can log in again without data loss
        r_res = client.post(
            f"/api/v1/platform/companies/{comp.id}/reactivate",
            json={"reason": "Audit completed", "confirm_password": "StrongPlat@123"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_res.status_code == 200
        assert r_res.json()["status"].upper() == "ACTIVE"

        t_relogin = client.post(
            "/api/v1/auth/login",
            json={"company_name": comp.name, "identifier": tenant_email, "password": "TenantPass@123"},
        )
        assert t_relogin.status_code == 200


def test_developer_permissions_session_revocation_last_owner_and_audit_filter(db_session):
    ts = datetime.now().strftime("%H%M%S%f")
    with TestClient(app) as client:
        owner_id, owner_tok = _login_platform(
            client, db_session, f"s4_perm_owner_{ts}@bandhsetu.com", PLATFORM_OWNER_ROLE, []
        )
        dev_id, dev_tok = _login_platform(
            client,
            db_session,
            f"s4_perm_dev_{ts}@bandhsetu.com",
            PLATFORM_DEVELOPER_ROLE,
            ["health:read"],
        )

        # Reject arbitrary or wildcard permissions
        assert (
            client.patch(
                f"/api/v1/platform/users/{dev_id}",
                json={"permissions": ["*"], "confirm_password": "StrongPlat@123"},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 400
        )
        assert (
            client.patch(
                f"/api/v1/platform/users/{dev_id}",
                json={"permissions": ["fake:permission"], "confirm_password": "StrongPlat@123"},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 400
        )

        # Require password re-auth for permission change
        assert (
            client.patch(
                f"/api/v1/platform/users/{dev_id}",
                json={"permissions": ["health:read", "logs:read"]},
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 401
        )

        # Valid permission update revokes developer's old JWT immediately
        upd = client.patch(
            f"/api/v1/platform/users/{dev_id}",
            json={"permissions": ["health:read", "audit:read"], "confirm_password": "StrongPlat@123"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert upd.status_code == 200
        assert (
            client.get(
                "/api/v1/platform/telemetry/health",
                headers={"Authorization": f"Bearer {dev_tok}"},
            ).status_code
            == 401
        )

        # Re-login developer & verify explicit session revocation
        _, dev_tok2 = _login_platform(
            client,
            db_session,
            f"s4_perm_dev_{ts}@bandhsetu.com",
            PLATFORM_DEVELOPER_ROLE,
            ["health:read", "audit:read"],
        )
        sess_res = client.get(
            f"/api/v1/platform/users/{dev_id}/sessions",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert sess_res.status_code == 200
        active_sess = [s for s in sess_res.json() if s["is_active"]]
        assert len(active_sess) >= 1

        rev = client.post(
            f"/api/v1/platform/sessions/{active_sess[0]['session_id']}/revoke",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert rev.status_code == 200
        assert (
            client.get(
                "/api/v1/platform/telemetry/health",
                headers={"Authorization": f"Bearer {dev_tok2}"},
            ).status_code
            == 401
        )

        # Last-owner protection: temporarily deactivate other owners and restore in finally
        other_owners = (
            db_session.query(PlatformUser)
            .filter(PlatformUser.role == PLATFORM_OWNER_ROLE, PlatformUser.id != owner_id, PlatformUser.is_active == True)
            .all()
        )
        try:
            for oo in other_owners:
                oo.is_active = False
            db_session.commit()

            assert (
                client.patch(
                    f"/api/v1/platform/users/{owner_id}",
                    json={"role": PLATFORM_DEVELOPER_ROLE, "confirm_password": "StrongPlat@123"},
                    headers={"Authorization": f"Bearer {owner_tok}"},
                ).status_code
                == 400
            )
        finally:
            for oo in other_owners:
                oo.is_active = True
            db_session.commit()

        # Paginated & filtered audit logs + immutability (no DELETE endpoint)
        aud = client.get(
            "/api/v1/platform/audit-logs?action=PLATFORM_SESSION_REVOKED&page=1&page_size=10",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert aud.status_code == 200
        assert aud.json()["total"] >= 1
        assert client.delete("/api/v1/platform/audit-logs", headers={"Authorization": f"Bearer {owner_tok}"}).status_code in (404, 405)
