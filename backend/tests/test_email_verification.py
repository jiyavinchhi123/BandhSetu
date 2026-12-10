import os

os.environ["TESTING"] = "1"

import json
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.rate_limiter import limiter
from app.core.security import create_access_token, hash_password
from app.database.indexes import ensure_multi_tenant_schema
from app.database.session import SessionLocal, engine
from app.main import app
from app.models.company import Company
from app.models.email_verification import EmailVerificationToken
from app.models.platform_user import PLATFORM_DEVELOPER_ROLE, PLATFORM_OWNER_ROLE, PlatformUser
from app.models.user import User
from app.services.email_verification_service import EmailVerificationService

ensure_multi_tenant_schema(engine)


@pytest.fixture
def db_session():
    limiter.reset()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _extract_token(html_body: str) -> str:
    marker = "/verify-email?token="
    idx = html_body.find(marker)
    assert idx != -1
    rest = html_body[idx:]
    end = rest.find('"')
    url = rest[:end] if end != -1 else rest.split()[0]
    qs = parse_qs(urlparse(url).query)
    return qs["token"][0]


def test_email_verification_template_and_token_security(monkeypatch):
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.bandhsetu.com")
    subject, html_body, text_body, verify_url = EmailVerificationService.build_verification_email(
        recipient_name="Jiya <Admin>",
        recipient_email="jiya@example.com",
        raw_token="raw_test_token_1234567890",
    )
    assert subject == "[BandhSetu] Verify Your Email Address"
    assert verify_url == "https://app.bandhsetu.com/verify-email?token=raw_test_token_1234567890"
    assert "#A50D3D" in html_body
    assert "Jiya &lt;Admin&gt;" in html_body
    assert "jiya@example.com" in html_body
    assert "Verify Email Address" in html_body
    assert "24 hours" in html_body
    assert verify_url in text_body
    assert "jiya@example.com" not in verify_url


def test_company_registration_verification_login_and_approval_independence(db_session, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_COMPANY_APPROVAL", True)
    monkeypatch.setattr(settings, "SMTP_USER", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy_pass")

    sent = []

    def _mock_smtp(to_email, subject, html_body, text_body):
        sent.append((to_email, subject, html_body))
        return True

    monkeypatch.setattr(EmailVerificationService, "_send_smtp_email", staticmethod(_mock_smtp))

    ts = datetime.now().strftime("%H%M%S%f")
    comp_name = f"Verify Co {ts}"
    owner_email = f"owner.ver.{ts}@example.com"
    owner_phone = f"98{ts[-8:]}"

    with TestClient(app) as client:
        # 1. Register new company -> unverified, no usable JWT issued, verification email sent
        reg = client.post(
            "/api/v1/auth/register-company",
            json={
                "company_name": comp_name,
                "full_name": "Verify Owner",
                "email": owner_email,
                "phone": owner_phone,
                "password": "StrongPass@123",
            },
        )
        assert reg.status_code == 201
        assert reg.json()["access_token"] == ""
        comp_code = reg.json()["company_code"]
        assert len(comp_code) == 10
        assert comp_code.isdigit()

        owner_user = db_session.query(User).filter(User.email == owner_email).first()
        assert owner_user is not None
        assert owner_user.is_email_verified is False

        assert len(sent) == 1
        assert sent[0][0] == owner_email
        assert sent[0][1] == "[BandhSetu] Verify Your Email Address"
        raw_token = _extract_token(sent[0][2])

        # Plaintext token is NOT stored in DB
        token_row = db_session.query(EmailVerificationToken).filter(
            EmailVerificationToken.user_type == "company",
            EmailVerificationToken.user_id == owner_user.id,
        ).first()
        assert token_row is not None
        assert token_row.token_hash != raw_token
        assert token_row.token_hash == EmailVerificationToken.hash_token(raw_token)

        # 2. Unverified login blocked with exact message (using 10-digit Company ID)
        login_unverified = client.post(
            "/api/v1/auth/login",
            json={"identifier": owner_email, "password": "StrongPass@123", "company_name": comp_code},
        )
        assert login_unverified.status_code == 403
        assert login_unverified.json()["detail"]["message"] == "Please verify your email address before accessing BandhSetu."

        # 3. Unverified user cannot access protected API even with a forged/existing token
        forged = create_access_token(
            data={"sub": str(owner_user.id), "role": "admin", "business_id": owner_user.business_id, "token_version": owner_user.token_version}
        )
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 403

        # 4. Invalid token rejected
        assert client.post("/api/v1/auth/verify-email", json={"token": "invalid_token_1234567890"}).status_code == 400

        # 5. Valid token verifies email, but does NOT bypass PENDING_REVIEW company approval
        ver = client.post("/api/v1/auth/verify-email", json={"token": raw_token})
        assert ver.status_code == 200
        assert ver.json()["verified"] is True

        db_session.refresh(owner_user)
        assert owner_user.is_email_verified is True

        comp = db_session.query(Company).filter(Company.id == owner_user.business_id).first()
        assert comp.status == "PENDING_REVIEW"

        # 6. Reused token rejected
        assert client.post("/api/v1/auth/verify-email", json={"token": raw_token}).status_code == 400

        # 7. Still blocked from login by company approval (not email verification)
        login_pending_comp = client.post(
            "/api/v1/auth/login",
            json={"identifier": owner_email, "password": "StrongPass@123", "company_name": comp_code},
        )
        assert login_pending_comp.status_code == 403
        assert "pending" in str(login_pending_comp.json()["detail"]).lower()

        # Approve company -> Admin login with company name only fails (401), login with 10-digit Company ID succeeds
        comp.status = "ACTIVE"
        db_session.commit()
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"identifier": owner_email, "password": "StrongPass@123", "company_name": comp_name},
            ).status_code
            == 401
        )
        login_ok = client.post(
            "/api/v1/auth/login",
            json={"identifier": owner_email, "password": "StrongPass@123", "company_name": comp_code},
        )
        assert login_ok.status_code == 200
        assert login_ok.json()["access_token"]


def test_expired_resend_cooldown_anti_enumeration_and_email_change_reverification(db_session, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_USER", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy_pass")

    sent = []

    def _mock_smtp(to_email, subject, html_body, text_body):
        sent.append((to_email, subject, html_body))
        return True

    monkeypatch.setattr(EmailVerificationService, "_send_smtp_email", staticmethod(_mock_smtp))

    ts = datetime.now().strftime("%H%M%S%f")
    mgr_email = f"mgr.ver.{ts}@example.com"
    mgr_phone = f"97{ts[-8:]}"

    with TestClient(app) as client:
        # Create a second company with a unique 10-digit Company ID
        comp_b = Company(
            code=f"4829{ts[-6:]}",
            name=f"Target Bandhej {ts}",
            email=f"target.{ts}@example.com",
            phone=f"95{ts[-8:]}",
            status="ACTIVE",
        )
        db_session.add(comp_b)
        db_session.commit()
        db_session.refresh(comp_b)

        # Guessing company name instead of 10-digit Company ID is rejected for manager registration
        bad_reg = client.post(
            "/api/v1/auth/register",
            json={
                "company_name": comp_b.name,
                "full_name": "Verify Manager",
                "email": mgr_email,
                "phone": mgr_phone,
                "password": "StrongPass@123",
            },
        )
        assert bad_reg.status_code == 404

        # Manager registration with exact 10-digit Company ID succeeds and binds to comp_b.id ONLY
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "company_name": comp_b.code,
                "full_name": "Verify Manager",
                "email": mgr_email,
                "phone": mgr_phone,
                "password": "StrongPass@123",
            },
        )
        assert reg.status_code == 201
        assert reg.json()["business_id"] == comp_b.id
        assert len(sent) == 1
        first_token = _extract_token(sent[0][2])

        # Expire the first token manually -> rejected
        row = db_session.query(EmailVerificationToken).filter(
            EmailVerificationToken.token_hash == EmailVerificationToken.hash_token(first_token)
        ).first()
        row.expires_at = datetime.utcnow() - timedelta(minutes=5)
        row.created_at = datetime.utcnow() - timedelta(minutes=5)  # allow resend cooldown
        db_session.commit()

        assert client.post("/api/v1/auth/verify-email", json={"token": first_token}).status_code == 400

        # Anti-enumeration on resend-verification (unknown email returns same 200 message)
        res_unknown = client.post("/api/v1/auth/resend-verification", json={"email": f"nobody.{ts}@example.com"})
        res_real = client.post("/api/v1/auth/resend-verification", json={"email": mgr_email})
        assert res_unknown.status_code == 200
        assert res_real.status_code == 200
        assert res_unknown.json()["message"] == res_real.json()["message"]
        assert len(sent) == 2
        second_token = _extract_token(sent[1][2])

        # Cooldown blocks immediate second resend (still returns 200 generic, no extra email sent)
        client.post("/api/v1/auth/resend-verification", json={"email": mgr_email})
        assert len(sent) == 2

        # Verify manager with second token -> transitions lock_reason from PENDING_VERIFICATION to PENDING_APPROVAL
        assert client.post("/api/v1/auth/verify-email", json={"token": second_token}).status_code == 200
        mgr = db_session.query(User).filter(User.email == mgr_email).first()
        assert mgr.business_id == comp_b.id
        assert mgr.is_email_verified is True
        assert mgr.lock_reason == "PENDING_APPROVAL"
        assert mgr.is_active is False

        # Activate manager and test email change re-verification & session invalidation
        mgr.is_active = True
        mgr.lock_reason = None
        db_session.commit()

        # Manager login using only company name (without exact 10-digit Company ID) MUST fail
        name_only_login = client.post(
            "/api/v1/auth/login",
            json={"identifier": mgr_email, "password": "StrongPass@123", "company_name": comp_b.name},
        )
        assert name_only_login.status_code == 401

        # Manager login using exact 10-digit Company ID succeeds
        login_mgr = client.post(
            "/api/v1/auth/login",
            json={"identifier": mgr_email, "password": "StrongPass@123", "company_name": comp_b.code},
        )
        assert login_mgr.status_code == 200
        tok = login_mgr.json()["access_token"]

        new_email = f"mgr.new.{ts}@example.com"
        upd = client.put(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {tok}"},
            json={"email": new_email},
        )
        assert upd.status_code == 200
        assert upd.json()["access_token"] is None
        assert len(sent) == 3
        assert sent[2][0] == new_email

        # Old token invalidated after email change
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401

        # New email login blocked until verified
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"identifier": new_email, "password": "StrongPass@123", "company_name": comp_b.code},
            ).status_code
            == 403
        )

        # Verify new email -> login works again with exact Company ID
        third_token = _extract_token(sent[2][2])
        assert client.post("/api/v1/auth/verify-email", json={"token": third_token}).status_code == 200
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"identifier": new_email, "password": "StrongPass@123", "company_name": comp_b.code},
            ).status_code
            == 200
        )


def test_platform_owner_and_developer_email_verification_enforcement(db_session, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_USER", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy_pass")

    sent = []

    def _mock_smtp(to_email, subject, html_body, text_body):
        sent.append((to_email, subject, html_body))
        return True

    monkeypatch.setattr(EmailVerificationService, "_send_smtp_email", staticmethod(_mock_smtp))

    ts = datetime.now().strftime("%H%M%S%f")
    for role in (PLATFORM_OWNER_ROLE, PLATFORM_DEVELOPER_ROLE):
        p_email = f"plat.{role.lower()}.{ts}@bandhsetu.com"
        p_user = PlatformUser(
            email=p_email,
            full_name=f"Verify {role}",
            hashed_password=hash_password("StrongPlat@123"),
            role=role,
            permissions_json=json.dumps(["health:read"] if role == PLATFORM_DEVELOPER_ROLE else ["*"]),
            is_active=True,
            is_locked=False,
            is_email_verified=False,
            token_version=1,
        )
        db_session.add(p_user)
        db_session.commit()
        db_session.refresh(p_user)

        with TestClient(app) as client:
            # Unverified platform user blocked before MFA challenge
            r_login = client.post(
                "/api/v1/platform/auth/login",
                json={"email": p_email, "password": "StrongPlat@123"},
            )
            assert r_login.status_code == 403
            assert r_login.json()["detail"]["message"] == "Please verify your email address before accessing BandhSetu."

            # Trigger verification via resend-verification
            assert client.post("/api/v1/auth/resend-verification", json={"email": p_email}).status_code == 200
            raw_tok = _extract_token(sent[-1][2])
            assert client.post("/api/v1/auth/verify-email", json={"token": raw_tok}).status_code == 200

            # Now platform login + MFA succeeds
            r_login_ok = client.post(
                "/api/v1/platform/auth/login",
                json={"email": p_email, "password": "StrongPlat@123"},
            )
            assert r_login_ok.status_code == 200
            ch = r_login_ok.json()
            r_mfa = client.post(
                "/api/v1/platform/auth/verify-mfa",
                json={"challenge_token": ch["challenge_token"], "code": ch["dev_mfa_code"]},
            )
            assert r_mfa.status_code == 200
            assert r_mfa.json()["access_token"]
