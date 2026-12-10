import os

os.environ["TESTING"] = "1"

import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.rate_limiter import limiter
from app.core.security import create_access_token, hash_password
from app.database.indexes import ensure_multi_tenant_schema
from app.database.session import SessionLocal, engine
from app.main import app
from app.models.company import Company
from app.models.platform_user import PLATFORM_DEVELOPER_ROLE, PLATFORM_OWNER_ROLE, PlatformUser
from app.models.telemetry import PlatformNotification
from app.models.user import User
from app.services.notification_service import NotificationService

ensure_multi_tenant_schema(engine)


@pytest.fixture
def db_session():
    limiter.reset()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _ensure_platform_user(db_session, email: str, role: str, perms: list[str], *, active: bool = True, locked: bool = False) -> PlatformUser:
    user = db_session.query(PlatformUser).filter(PlatformUser.email == email).first()
    if not user:
        user = PlatformUser(
            email=email,
            full_name=f"Test {role}",
            hashed_password=hash_password("StrongPlat@123"),
            role=role,
            permissions_json=json.dumps(perms),
            is_active=active,
            is_locked=locked,
            token_version=1,
        )
        db_session.add(user)
    else:
        user.role = role
        user.permissions_json = json.dumps(perms)
        user.hashed_password = hash_password("StrongPlat@123")
        user.is_active = active
        user.is_locked = locked
        user.failed_login_attempts = 0
        user.login_locked_until = None
    db_session.commit()
    db_session.refresh(user)
    return user


def _login_platform(client: TestClient, email: str) -> str:
    ch = client.post("/api/v1/platform/auth/login", json={"email": email, "password": "StrongPlat@123"}).json()
    return client.post(
        "/api/v1/platform/auth/verify-mfa",
        json={"challenge_token": ch["challenge_token"], "code": ch["dev_mfa_code"]},
    ).json()["access_token"]


def test_company_registration_html_email_design_and_xss_safety(monkeypatch):
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.bandhsetu.com/")
    html_body, text_body, review_url = NotificationService.build_company_registration_email(
        company_code="COMP-0099",
        company_name="Siyarang <Bandhej>",
        owner_name="Jiya Vinchhi",
        owner_email="jiya@example.com",
        registered_at_ist="10 Dec 2026, 02:15 PM IST",
        company_status="PENDING_REVIEW",
    )

    assert review_url == "https://app.bandhsetu.com/dev-console/companies/COMP-0099"
    assert "#A50D3D" in html_body
    assert 'name="viewport"' in html_body
    assert "max-width:600px; width:100%" in html_body
    assert "New Company Registration" in html_body
    assert "PENDING APPROVAL" in html_body
    assert "Hello Platform Developer," in html_body
    assert "Company Information" in html_body
    assert "Siyarang &lt;Bandhej&gt;" in html_body
    assert "COMP-0099" in html_body
    assert "Jiya Vinchhi" in html_body
    assert "jiya@example.com" in html_body
    assert "10 Dec 2026, 02:15 PM IST" in html_body
    assert "Pending Review" in html_body
    assert "Review Company Registration" in html_body
    assert "https://app.bandhsetu.com/dev-console/companies/COMP-0099" in html_body
    assert "BandhSetu Platform Team" in html_body

    # Plaintext fallback also includes deep link & status
    assert "https://app.bandhsetu.com/dev-console/companies/COMP-0099" in text_body
    assert "Pending Review" in text_body
    assert "manager" not in html_body.lower()
    assert "artisan" not in html_body.lower()


def test_company_registration_sends_to_active_developers_and_optional_owner(db_session, monkeypatch):
    db_session.query(PlatformNotification).delete()
    db_session.commit()

    ts = datetime.now().strftime("%H%M%S%f")
    dev_active = f"dev.active.{ts}@bandhsetu.com"
    dev_locked = f"dev.locked.{ts}@bandhsetu.com"
    owner_email = f"owner.{ts}@bandhsetu.com"

    _ensure_platform_user(db_session, dev_active, PLATFORM_DEVELOPER_ROLE, ["companies:metadata", "companies:approve"], active=True, locked=False)
    _ensure_platform_user(db_session, dev_locked, PLATFORM_DEVELOPER_ROLE, ["companies:metadata"], active=True, locked=True)
    _ensure_platform_user(db_session, owner_email, PLATFORM_OWNER_ROLE, [], active=True, locked=False)

    monkeypatch.setattr(settings, "PLATFORM_ALERT_EMAILS", None)
    monkeypatch.setattr(settings, "NOTIFY_OWNER_ON_COMPANY_REG", True)
    monkeypatch.setattr(settings, "SMTP_USER", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy_pass")
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.bandhsetu.com")

    delivered = []

    def _mock_smtp(to_email, severity, title, msg, notification_type="ALERT", **kwargs):
        delivered.append((to_email, notification_type, kwargs.get("custom_html", "")))
        return True, None

    monkeypatch.setattr(NotificationService, "_send_smtp_alert_email", staticmethod(_mock_smtp))

    recips_with_owner = NotificationService.get_company_registration_recipients(db_session)
    assert dev_active in recips_with_owner
    assert owner_email in recips_with_owner
    assert dev_locked not in recips_with_owner

    monkeypatch.setattr(settings, "NOTIFY_OWNER_ON_COMPANY_REG", False)
    recips_dev_only = NotificationService.get_company_registration_recipients(db_session)
    assert dev_active in recips_dev_only
    assert owner_email not in recips_dev_only

    NotificationService.notify_company_registration(
        company_id=987654,
        company_code="COMP-9876",
        company_name="DeepLink Textiles",
        owner_name="Test Owner",
        owner_email="textile.owner@example.com",
        registered_at_ist="10 Dec 2026, 02:20 PM IST",
        company_status="PENDING_REVIEW",
    )

    sent_targets = [row[0] for row in delivered]
    assert dev_active in sent_targets
    assert dev_locked not in sent_targets
    assert all("/dev-console/companies/COMP-9876" in row[2] for row in delivered)


def test_deeplink_company_review_endpoint_authorization_and_actions(db_session):
    ts = datetime.now().strftime("%H%M%S%f")
    comp_code = f"COMP-{ts[-6:]}"
    comp = Company(
        code=comp_code,
        name=f"DeepLink Co {ts}",
        email=f"co.{ts}@example.com",
        phone=f"98{ts[-8:]}",
        status="PENDING_REVIEW",
    )
    db_session.add(comp)
    db_session.commit()
    db_session.refresh(comp)

    dev_email = f"dev.dl.{ts}@bandhsetu.com"
    noperm_email = f"dev.noperm.{ts}@bandhsetu.com"
    owner_email = f"owner.dl.{ts}@bandhsetu.com"
    _ensure_platform_user(db_session, dev_email, PLATFORM_DEVELOPER_ROLE, ["companies:metadata", "companies:approve"])
    _ensure_platform_user(db_session, noperm_email, PLATFORM_DEVELOPER_ROLE, ["health:read"])
    _ensure_platform_user(db_session, owner_email, PLATFORM_OWNER_ROLE, [])

    comp_admin_token = create_access_token(
        data={"sub": "999", "role": "admin", "business_id": comp.id, "token_version": 1},
    )

    with TestClient(app) as client:
        # 1. Unauthenticated caller blocked
        assert client.get(f"/api/v1/platform/companies/by-code/{comp_code}").status_code in (401, 403)

        # 2. Company Admin token blocked
        assert (
            client.get(
                f"/api/v1/platform/companies/by-code/{comp_code}",
                headers={"Authorization": f"Bearer {comp_admin_token}"},
            ).status_code
            in (401, 403)
        )

        # 3. Developer without companies:metadata blocked
        noperm_token = _login_platform(client, noperm_email)
        assert (
            client.get(
                f"/api/v1/platform/companies/by-code/{comp_code}",
                headers={"Authorization": f"Bearer {noperm_token}"},
            ).status_code
            == 403
        )

        # 4. Authorized Developer gets permitted metadata only (no owner/manager PII)
        dev_token = _login_platform(client, dev_email)
        res = client.get(
            f"/api/v1/platform/companies/by-code/{comp_code}",
            headers={"Authorization": f"Bearer {dev_token}"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["code"] == comp_code
        assert body["status"] == "PENDING_REVIEW"
        assert "owner_email" not in body
        assert "owner_name" not in body
        assert "manager_count" in body
        assert "artisan_count" in body

        # 5. Never allow approval via GET
        assert (
            client.get(
                f"/api/v1/platform/companies/{comp.id}/approve",
                headers={"Authorization": f"Bearer {dev_token}"},
            ).status_code
            == 405
        )

        # 6. Developer approves via authenticated POST with password confirmation
        approve_res = client.post(
            f"/api/v1/platform/companies/{comp.id}/approve",
            headers={"Authorization": f"Bearer {dev_token}"},
            json={"confirm_password": "StrongPlat@123", "reason": "Verified registration"},
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["status"] == "ACTIVE"

        # 7. Platform Owner sees owner metadata
        owner_token = _login_platform(client, owner_email)
        owner_res = client.get(
            f"/api/v1/platform/companies/by-code/{comp_code}",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert owner_res.status_code == 200
        assert owner_res.json()["owner_email"] == comp.email
