import os

os.environ["TESTING"] = "1"

import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.rate_limiter import limiter
from app.core.security import hash_password
from app.database.indexes import ensure_multi_tenant_schema
from app.database.session import SessionLocal, engine
from app.main import app
from app.models.audit_log import AuditLog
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


def _login_platform(client: TestClient, db_session, email: str, role: str, perms: list[str]) -> str:
    user = db_session.query(PlatformUser).filter(PlatformUser.email == email).first()
    if not user:
        user = PlatformUser(
            email=email,
            full_name=f"Approval {role}",
            hashed_password=hash_password("StrongPlat@123"),
            role=role,
            permissions_json=json.dumps(perms),
            is_active=True,
            is_locked=False,
            is_email_verified=True,
            token_version=1,
        )
        db_session.add(user)
    else:
        user.role = role
        user.permissions_json = json.dumps(perms)
        user.hashed_password = hash_password("StrongPlat@123")
        user.is_active = True
        user.is_locked = False
        user.is_email_verified = True
        user.failed_login_attempts = 0
        user.login_locked_until = None
    db_session.commit()

    ch = client.post("/api/v1/platform/auth/login", json={"email": email, "password": "StrongPlat@123"}).json()
    return client.post(
        "/api/v1/platform/auth/verify-mfa",
        json={"challenge_token": ch["challenge_token"], "code": ch["dev_mfa_code"]},
    ).json()["access_token"]


def test_new_company_registration_notification_approval_and_smtp_failure_safety(db_session, monkeypatch):
    db_session.query(PlatformNotification).delete()
    db_session.commit()

    monkeypatch.setattr(settings, "REQUIRE_COMPANY_APPROVAL", True)
    monkeypatch.setattr(settings, "SMTP_USER", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy_pass")
    monkeypatch.setattr(settings, "PLATFORM_ALERT_EMAILS", "platform.owner@bandhsetu.com")

    sent_emails = []

    def _mock_smtp(to_email, severity, title, msg, notification_type="ALERT", **kwargs):
        sent_emails.append((to_email, severity, title, msg, notification_type))
        if len(sent_emails) == 1:
            # Simulate SMTP failure on first attempt — registration MUST still succeed
            return False, "SMTPException: simulated failure"
        return True, None

    monkeypatch.setattr(NotificationService, "_send_smtp_alert_email", staticmethod(_mock_smtp))

    ts = datetime.now().strftime("%H%M%S%f")
    comp_name = f"Kutch Bandhej {ts}"
    owner_email = f"owner_{ts}@kutchbandhej.com"
    owner_phone = f"98{ts[-8:]}"

    with TestClient(app) as client:
        # 1. Register new company -> defaults to PENDING_REVIEW, SMTP failure does NOT roll back registration
        reg = client.post(
            "/api/v1/auth/register-company",
            json={
                "company_name": comp_name,
                "full_name": "Kutch Owner",
                "email": owner_email,
                "phone": owner_phone,
                "password": "StrongPass@123",
            },
        )
        assert reg.status_code == 201
        reg_data = reg.json()
        assert reg_data["access_token"] == ""  # No usable JWT issued while PENDING_REVIEW
        comp_id = reg_data["business_id"]
        comp_code = reg_data["company_code"]

        comp_row = db_session.query(Company).filter(Company.id == comp_id).first()
        assert comp_row is not None
        assert comp_row.status == "PENDING_REVIEW"

        # Owner notification recorded with COMPANY_REGISTRATION and company details
        reg_notif = (
            db_session.query(PlatformNotification)
            .filter(PlatformNotification.notification_type == "COMPANY_REGISTRATION")
            .first()
        )
        assert reg_notif is not None
        assert comp_name in reg_notif.message
        assert comp_code in reg_notif.message
        assert owner_email in reg_notif.message

        # Duplicate registration notification for same company is suppressed
        NotificationService.notify_company_registration(
            company_id=comp_id,
            company_code=comp_code,
            company_name=comp_name,
            owner_name="Kutch Owner",
            owner_email=owner_email,
            registered_at_ist="now",
            company_status="PENDING_REVIEW",
        )
        assert len(sent_emails) == 1

        # Verify owner email so company approval tests isolate approval workflow cleanly
        owner_u = db_session.query(User).filter(User.email == owner_email).first()
        owner_u.is_email_verified = True
        db_session.commit()

        # 2. Company login blocked while PENDING_REVIEW
        login_pending = client.post(
            "/api/v1/auth/login",
            json={"company_name": comp_code, "identifier": owner_email, "password": "StrongPass@123"},
        )
        assert login_pending.status_code == 403
        assert "pending" in login_pending.json()["detail"].lower()

        # 3. Developer cannot approve or reject company
        owner_tok = _login_platform(client, db_session, f"app_owner_{ts}@bandhsetu.com", PLATFORM_OWNER_ROLE, [])
        dev_tok = _login_platform(
            client,
            db_session,
            f"app_dev_{ts}@bandhsetu.com",
            PLATFORM_DEVELOPER_ROLE,
            ["companies:metadata"],
        )
        assert (
            client.post(
                f"/api/v1/platform/companies/{comp_id}/approve",
                json={"confirm_password": "StrongPlat@123"},
                headers={"Authorization": f"Bearer {dev_tok}"},
            ).status_code
            == 403
        )

        # 4. Company Directory lists PENDING_REVIEW with filter; Developer without Owner role sees NO owner PII
        dir_res = client.get(
            f"/api/v1/platform/companies/directory?status=PENDING_REVIEW&search={comp_code}",
            headers={"Authorization": f"Bearer {dev_tok}"},
        )
        assert dir_res.status_code == 200
        assert dir_res.json()["total"] == 1
        dev_item = dir_res.json()["items"][0]
        assert "owner_email" not in dev_item
        assert "owner_name" not in dev_item
        assert "manager_count" in dev_item
        assert "artisan_count" in dev_item

        # Owner DOES see owner_email in directory
        dir_owner = client.get(
            f"/api/v1/platform/companies/directory?status=PENDING_REVIEW&search={comp_code}",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert dir_owner.status_code == 200
        assert dir_owner.json()["items"][0]["owner_email"] == owner_email

        # 5. Owner approves company -> ACTIVE, audit logged, owner can log in
        app_res = client.post(
            f"/api/v1/platform/companies/{comp_id}/approve",
            json={"confirm_password": "StrongPlat@123", "reason": "Verified GST"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert app_res.status_code == 200
        assert app_res.json()["status"] == "ACTIVE"

        login_ok = client.post(
            "/api/v1/auth/login",
            json={"company_name": comp_code, "identifier": owner_email, "password": "StrongPass@123"},
        )
        assert login_ok.status_code == 200
        tenant_tok = login_ok.json()["access_token"]
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tenant_tok}"}).status_code == 200

        # 6. Owner suspends -> existing session immediately blocked, then reactivates -> access restored
        susp = client.post(
            f"/api/v1/platform/companies/{comp_id}/suspend",
            json={"reason": "Compliance review", "confirm_password": "StrongPlat@123"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert susp.status_code == 200
        assert susp.json()["status"] == "SUSPENDED"
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tenant_tok}"}).status_code in (401, 403)

        # 7. Reject workflow check on a second company
        reg2 = client.post(
            "/api/v1/auth/register-company",
            json={
                "company_name": f"Reject Co {ts}",
                "full_name": "Reject Owner",
                "email": f"rej_{ts}@example.com",
                "phone": f"97{ts[-8:]}",
                "password": "StrongPass@123",
            },
        ).json()
        rej_res = client.post(
            f"/api/v1/platform/companies/{reg2['business_id']}/reject",
            json={"reason": "Incomplete business details", "confirm_password": "StrongPlat@123"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert rej_res.status_code == 200
        assert rej_res.json()["status"] == "REJECTED"
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"company_name": reg2["company_code"], "identifier": f"rej_{ts}@example.com", "password": "StrongPass@123"},
            ).status_code
            == 403
        )

    assert (
        db_session.query(AuditLog)
        .filter(AuditLog.action == "COMPANY_APPROVED", AuditLog.business_id == 0)
        .first()
        is not None
    )
    assert (
        db_session.query(AuditLog)
        .filter(AuditLog.action == "COMPANY_REJECTED", AuditLog.business_id == 0)
        .first()
        is not None
    )


def test_developer_onboarding_approval_and_strict_tenant_isolation(db_session, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_COMPANY_APPROVAL", True)
    ts = datetime.now().strftime("%H%M%S%f")

    with TestClient(app) as client:
        # Register a pending company
        reg = client.post(
            "/api/v1/auth/register-company",
            json={
                "company_name": f"DevOnboard {ts}",
                "full_name": "Secret Owner Name",
                "email": f"secret_owner_{ts}@onboard.com",
                "phone": f"96{ts[-8:]}",
                "password": "StrongPass@123",
            },
        ).json()
        comp_id = reg["business_id"]

        # Developer with companies:metadata + companies:approve
        dev_app_tok = _login_platform(
            client,
            db_session,
            f"dev_app_{ts}@bandhsetu.com",
            PLATFORM_DEVELOPER_ROLE,
            ["companies:metadata", "companies:approve"],
        )

        # 1. Developer cannot access tenant manager, worker, or payment/ledger APIs
        for ep in ("/api/v1/managers/", "/api/v1/workers/", "/api/v1/payments/ledger/1", "/api/v1/analytics/dashboard"):
            assert client.get(ep, headers={"Authorization": f"Bearer {dev_app_tok}"}).status_code in (401, 403)

        # 2. Developer can approve PENDING_REVIEW company, but NOT suspend or reactivate it
        app_res = client.post(
            f"/api/v1/platform/companies/{comp_id}/approve",
            json={"confirm_password": "StrongPlat@123", "reason": "Onboarding verified"},
            headers={"Authorization": f"Bearer {dev_app_tok}"},
        )
        assert app_res.status_code == 200
        assert app_res.json()["status"] == "ACTIVE"

        assert (
            client.post(
                f"/api/v1/platform/companies/{comp_id}/suspend",
                json={"reason": "Should fail", "confirm_password": "StrongPlat@123"},
                headers={"Authorization": f"Bearer {dev_app_tok}"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/platform/companies/{comp_id}/reactivate",
                json={"reason": "Should fail", "confirm_password": "StrongPlat@123"},
                headers={"Authorization": f"Bearer {dev_app_tok}"},
            ).status_code
            == 403
        )

        # 3. Company Owner can view their own managers, but cannot touch another company's managers
        t_owner = db_session.query(User).filter(User.email == f"secret_owner_{ts}@onboard.com").first()
        t_owner.is_email_verified = True
        db_session.commit()
        t_login = client.post(
            "/api/v1/auth/login",
            json={"company_name": reg["company_code"], "identifier": f"secret_owner_{ts}@onboard.com", "password": "StrongPass@123"},
        ).json()
        tenant_tok = t_login["access_token"]
        assert client.get("/api/v1/managers/", headers={"Authorization": f"Bearer {tenant_tok}"}).status_code == 200
        # Cross-company IDOR on manager id=1 (Company 1) is blocked
        assert client.put(
            "/api/v1/managers/1/toggle-lock",
            json={"lock": True, "reason": "IDOR"},
            headers={"Authorization": f"Bearer {tenant_tok}"},
        ).status_code in (403, 404)
