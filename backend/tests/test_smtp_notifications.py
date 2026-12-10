import os

os.environ["TESTING"] = "1"

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.rate_limiter import limiter
from app.core.security import hash_password
from app.core.telemetry import PlatformTelemetryCollector, telemetry
from app.database.indexes import ensure_multi_tenant_schema
from app.database.session import SessionLocal, engine
from app.main import app
from app.models.platform_user import PLATFORM_DEVELOPER_ROLE, PLATFORM_OWNER_ROLE, PlatformUser
from app.models.telemetry import (
    PlatformAlert,
    PlatformNotification,
    PlatformNotificationSettings,
    TelemetryMetricBucket,
)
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
            full_name=f"SMTP {role}",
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

    ch = client.post("/api/v1/platform/auth/login", json={"email": email, "password": "StrongPlat@123"}).json()
    return client.post(
        "/api/v1/platform/auth/verify-mfa",
        json={"challenge_token": ch["challenge_token"], "code": ch["dev_mfa_code"]},
    ).json()["access_token"]


def _reset_notifications(db_session):
    db_session.query(PlatformNotification).delete()
    db_session.query(PlatformNotificationSettings).delete()
    db_session.query(PlatformAlert).delete()
    db_session.query(TelemetryMetricBucket).delete()
    db_session.commit()


def test_simplified_gmail_settings_test_email_and_no_secret_leak(db_session, monkeypatch):
    _reset_notifications(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "super_secret_app_password_123")
    monkeypatch.setattr(NotificationService, "_send_smtp_alert_email", staticmethod(lambda *a, **kw: (True, None)))

    ts = datetime.now().strftime("%H%M%S%f")
    with TestClient(app) as client:
        owner_tok = _login_platform(client, db_session, f"smtp_owner_{ts}@bandhsetu.com", PLATFORM_OWNER_ROLE, [])
        dev_tok = _login_platform(client, db_session, f"smtp_dev_{ts}@bandhsetu.com", PLATFORM_DEVELOPER_ROLE, ["alerts:read"])

        # Developer cannot toggle settings or send test email
        assert (
            client.patch(
                "/api/v1/platform/notifications/settings",
                json={"email_enabled": False},
                headers={"Authorization": f"Bearer {dev_tok}"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/platform/notifications/test",
                json={},
                headers={"Authorization": f"Bearer {dev_tok}"},
            ).status_code
            == 403
        )

        # Simplified settings expose connection status, sender, owner recipients — never SMTP_PASSWORD
        r_get = client.get("/api/v1/platform/notifications/settings", headers={"Authorization": f"Bearer {owner_tok}"})
        assert r_get.status_code == 200
        assert "super_secret_app_password_123" not in r_get.text
        data = r_get.json()
        assert data["smtp_status"]["connected"] is True
        assert data["smtp_status"]["sender_email"] == "bandhsetu27@gmail.com"
        assert len(data["smtp_status"]["owner_recipients"]) >= 1

        # Owner sends test email directly to registered Owner email
        r_test = client.post(
            "/api/v1/platform/notifications/test",
            json={},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_test.status_code == 200
        assert r_test.json()["status"] == "Delivered"


def test_alert_trigger_recovery_email_retries_and_secret_redaction(db_session, monkeypatch):
    _reset_notifications(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "secret_pass_xyz")
    monkeypatch.setattr(settings, "PLATFORM_ALERT_EMAILS", "owner.ops@bandhsetu.com")

    send_calls = []

    def _mock_smtp(to_email, severity, title, msg, notification_type="ALERT", **kwargs):
        send_calls.append((to_email, severity, title, notification_type))
        if len(send_calls) == 1 and to_email == "owner.ops@bandhsetu.com":
            return False, "SMTPException: auth failed using secret_pass_xyz"
        return True, None

    monkeypatch.setattr(NotificationService, "_send_smtp_alert_email", staticmethod(_mock_smtp))

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    db_session.add(
        TelemetryMetricBucket(
            bucket_start=now_naive.replace(second=0, microsecond=0),
            instance_id="smtp-test-1",
            endpoint="POST /api/v1/fail",
            request_count=20,
            total_latency_ms=200.0,
            max_latency_ms=20.0,
            latency_samples_json="[10.0]",
            status_2xx=10,
            status_5xx=10,
        )
    )
    db_session.commit()

    c = PlatformTelemetryCollector()
    c.evaluate_alerts(db_session)

    # First attempt failed -> logged as Failed, password redacted, retry scheduled
    failed_row = (
        db_session.query(PlatformNotification)
        .filter(
            PlatformNotification.channel == "email",
            PlatformNotification.notification_type == "ALERT",
            PlatformNotification.delivery_status == "Failed",
        )
        .first()
    )
    assert failed_row is not None
    assert "secret_pass_xyz" not in (failed_row.failure_reason or "")
    assert failed_row.next_retry_at is not None

    # Duplicate alert evaluation within cooldown does NOT re-send
    calls_before = len(send_calls)
    c.evaluate_alerts(db_session)
    assert len(send_calls) == calls_before

    # Retry succeeds and updates status to Delivered
    failed_row.next_retry_at = now_naive - timedelta(seconds=5)
    db_session.commit()
    processed = NotificationService.process_pending_retries(db_session)
    assert processed == 1
    db_session.refresh(failed_row)
    assert failed_row.delivery_status == "Delivered"
    assert failed_row.retry_count == 1

    # Clearing failing buckets auto-resolves and dispatches RECOVERY email
    db_session.query(TelemetryMetricBucket).delete()
    db_session.commit()
    c.evaluate_alerts(db_session)

    rec_row = (
        db_session.query(PlatformNotification)
        .filter(PlatformNotification.channel == "email", PlatformNotification.notification_type == "RECOVERY")
        .first()
    )
    assert rec_row is not None
    assert rec_row.delivery_status == "Delivered"


def test_security_crash_and_external_heartbeat_notifications(db_session, monkeypatch):
    _reset_notifications(db_session)
    monkeypatch.setattr(settings, "SMTP_USER", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "smtp_pass_test")
    monkeypatch.setattr(settings, "PLATFORM_ALERT_EMAILS", "sec@bandhsetu.com")
    monkeypatch.setattr(settings, "EXTERNAL_MONITOR_SECRET", "ext-secret-999")
    monkeypatch.setattr(NotificationService, "_send_smtp_alert_email", staticmethod(lambda *a, **kw: (True, None)))

    NotificationService.notify_event_async(
        notification_type="CRASH",
        event_key="post_orders_500",
        severity="CRITICAL",
        title="Backend Server Unavailable",
        sanitized_message="POST /api/v1/orders crashed",
    )
    NotificationService.notify_event_async(
        notification_type="SECURITY",
        event_key="lockout_1",
        severity="CRITICAL",
        title="Security Lockout",
        sanitized_message="Account locked after 5 failed attempts",
    )

    types = {r.notification_type for r in db_session.query(PlatformNotification).all()}
    assert "CRASH" in types
    assert "SECURITY" in types

    with TestClient(app) as client:
        assert client.post("/api/v1/platform/telemetry/external-heartbeat", headers={"X-Uptime-Secret": "wrong"}).status_code == 403
        hb = client.post("/api/v1/platform/telemetry/external-heartbeat", headers={"X-Uptime-Secret": "ext-secret-999"})
        assert hb.status_code == 200
        cfg = db_session.query(PlatformNotificationSettings).first()
        assert cfg.external_monitor_enabled is True
        assert cfg.last_external_check_at is not None
        cfg.external_monitor_enabled = False
        cfg.last_external_check_at = None
        db_session.commit()
