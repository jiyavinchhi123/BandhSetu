import os

os.environ["TESTING"] = "1"

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.rate_limiter import limiter
from app.core.security import hash_password
from app.core.telemetry import PlatformTelemetryCollector, telemetry
from app.database.session import SessionLocal
from app.main import app
from app.models.audit_log import AuditLog
from app.models.platform_user import PLATFORM_DEVELOPER_ROLE, PLATFORM_OWNER_ROLE, PlatformUser
from app.models.telemetry import (
    AlertRuleConfig,
    PlatformAlert,
    PlatformEvaluatorLock,
    PlatformIncident,
    PlatformNotification,
    TelemetryHealthCheck,
    TelemetryMetricBucket,
)
from app.services.notification_service import NotificationService


@pytest.fixture
def db_session():
    limiter.reset()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _ensure_user_and_login(client: TestClient, db_session, email: str, role: str, perms: list[str]) -> tuple[int, str]:
    user = db_session.query(PlatformUser).filter(PlatformUser.email == email).first()
    if not user:
        user = PlatformUser(
            email=email,
            full_name=f"Stage3 {role}",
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


def _clear_alert_state(db_session):
    db_session.query(PlatformIncident).delete()
    db_session.query(PlatformNotification).delete()
    db_session.query(PlatformAlert).delete()
    db_session.query(TelemetryMetricBucket).delete()
    db_session.query(TelemetryHealthCheck).delete()
    db_session.query(PlatformEvaluatorLock).delete()
    db_session.commit()


def test_alert_rules_p95_consecutive_hc_dedup_cooldown_and_reopen(db_session):
    _clear_alert_state(db_session)
    telemetry.ensure_default_alert_rules(db_session)

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    # 1. Single transient health failure must NOT trigger HEALTH_CHECK_FAILED (requires 2 consecutive)
    db_session.add(TelemetryHealthCheck(checked_at=now_naive - timedelta(minutes=2), status="healthy", db_connected=True, db_latency_ms=2.0))
    db_session.add(TelemetryHealthCheck(checked_at=now_naive - timedelta(minutes=1), status="degraded", db_connected=True, db_latency_ms=2.0))
    # 2. High p95 latency (>500ms with >=20 samples) + High 5xx rate
    samples = [650.0] * 25
    db_session.add(
        TelemetryMetricBucket(
            bucket_start=now_naive.replace(second=0, microsecond=0),
            instance_id="s3-inst-1",
            endpoint="GET /api/v1/heavy",
            request_count=25,
            total_latency_ms=16250.0,
            max_latency_ms=700.0,
            latency_samples_json=json.dumps(samples),
            status_2xx=20,
            status_5xx=5,
        )
    )
    db_session.commit()

    c = PlatformTelemetryCollector()
    c.evaluate_alerts(db_session)

    hc_alert = db_session.query(PlatformAlert).filter(PlatformAlert.alert_key == "HEALTH_CHECK_FAILED").first()
    assert hc_alert is None  # Transient single blip ignored

    lat_alert = db_session.query(PlatformAlert).filter(PlatformAlert.alert_key == "HIGH_P95_LATENCY").first()
    assert lat_alert is not None
    assert lat_alert.status == "Triggered"
    assert lat_alert.occurrence_count == 1

    # Re-evaluation increments occurrence_count (dedup)
    c.evaluate_alerts(db_session)
    db_session.refresh(lat_alert)
    assert lat_alert.occurrence_count == 2

    # Resolve manually and verify cooldown prevents immediate reopen
    lat_alert.status = "Resolved"
    lat_alert.resolved_at = now_naive - timedelta(minutes=1)
    db_session.commit()
    c.evaluate_alerts(db_session)
    db_session.refresh(lat_alert)
    assert lat_alert.status == "Resolved"

    # Once cooldown has elapsed, recurrence reopens the alert
    lat_alert.resolved_at = now_naive - timedelta(minutes=30)
    db_session.commit()
    c.evaluate_alerts(db_session)
    db_session.refresh(lat_alert)
    assert lat_alert.status == "Reopened"
    assert lat_alert.reopened_count == 1


def test_alert_lifecycle_incident_workflow_permissions_and_audit(db_session):
    _clear_alert_state(db_session)
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    alert = PlatformAlert(
        alert_key="HIGH_5XX_RATE",
        severity="CRITICAL",
        status="Triggered",
        title="High 5xx Error Rate",
        message="5xx error rate spiked.",
        triggered_at=now_naive,
        last_seen_at=now_naive,
        occurrence_count=3,
    )
    db_session.add(alert)
    db_session.commit()

    ts = datetime.now().strftime("%H%M%S%f")
    with TestClient(app) as client:
        owner_id, owner_tok = _ensure_user_and_login(
            client, db_session, f"s3_owner_{ts}@bandhsetu.com", PLATFORM_OWNER_ROLE, []
        )
        dev_ack_id, dev_ack_tok = _ensure_user_and_login(
            client,
            db_session,
            f"s3_dev_ack_{ts}@bandhsetu.com",
            PLATFORM_DEVELOPER_ROLE,
            ["alerts:read", "alerts:acknowledge"],
        )
        _, dev_read_tok = _ensure_user_and_login(
            client,
            db_session,
            f"s3_dev_read_{ts}@bandhsetu.com",
            PLATFORM_DEVELOPER_ROLE,
            ["alerts:read"],
        )

        # Read-only developer cannot acknowledge or resolve or configure rules
        assert (
            client.post(
                f"/api/v1/platform/alerts/{alert.id}/acknowledge",
                headers={"Authorization": f"Bearer {dev_read_tok}"},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                "/api/v1/platform/alert-rules/HIGH_5XX_RATE",
                json={"threshold_value": 10.0},
                headers={"Authorization": f"Bearer {dev_ack_tok}"},
            ).status_code
            == 403
        )

        # Owner can update alert rule + audit logged
        r_rule = client.patch(
            "/api/v1/platform/alert-rules/HIGH_5XX_RATE",
            json={"threshold_value": 8.5},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_rule.status_code == 200
        assert r_rule.json()["threshold_value"] == 8.5

        # Developer with alerts:acknowledge can acknowledge alert
        r_ack = client.post(
            f"/api/v1/platform/alerts/{alert.id}/acknowledge",
            headers={"Authorization": f"Bearer {dev_ack_tok}"},
        )
        assert r_ack.status_code == 200
        assert r_ack.json()["status"] == "Acknowledged"

        # Create incident from alert
        r_inc = client.post(
            "/api/v1/platform/incidents",
            json={
                "title": "API 5xx outage",
                "severity": "CRITICAL",
                "source_alert_id": alert.id,
                "assigned_to_id": dev_ack_id,
            },
            headers={"Authorization": f"Bearer {dev_ack_tok}"},
        )
        assert r_inc.status_code == 201
        inc_id = r_inc.json()["id"]

        # Duplicate incident from same alert must be blocked (409)
        r_dup = client.post(
            "/api/v1/platform/incidents",
            json={"title": "Dup", "severity": "CRITICAL", "source_alert_id": alert.id},
            headers={"Authorization": f"Bearer {dev_ack_tok}"},
        )
        assert r_dup.status_code == 409

        # Add note + transition to Investigating
        assert (
            client.post(
                f"/api/v1/platform/incidents/{inc_id}/notes",
                json={"note": "Checking DB pool saturation."},
                headers={"Authorization": f"Bearer {dev_ack_tok}"},
            ).status_code
            == 201
        )
        r_upd = client.patch(
            f"/api/v1/platform/incidents/{inc_id}",
            json={"status": "Investigating", "root_cause": "Worker pool exhaustion"},
            headers={"Authorization": f"Bearer {dev_ack_tok}"},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["status"] == "Investigating"

        # Developer without alerts:resolve cannot resolve incident or alert
        assert (
            client.patch(
                f"/api/v1/platform/incidents/{inc_id}",
                json={"status": "Resolved"},
                headers={"Authorization": f"Bearer {dev_ack_tok}"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/platform/alerts/{alert.id}/resolve",
                json={"resolution_note": "Tried resolving"},
                headers={"Authorization": f"Bearer {dev_ack_tok}"},
            ).status_code
            == 403
        )

        # Owner resolves both incident and alert
        r_res_inc = client.patch(
            f"/api/v1/platform/incidents/{inc_id}",
            json={"status": "Resolved", "resolution_summary": "Restarted pool."},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_res_inc.status_code == 200
        assert r_res_inc.json()["status"] == "Resolved"
        assert r_res_inc.json()["resolved_at_ist"] is not None

        r_res_al = client.post(
            f"/api/v1/platform/alerts/{alert.id}/resolve",
            json={"resolution_note": "Verified healthy."},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_res_al.status_code == 200
        assert r_res_al.json()["status"] == "Resolved"

    # Audit history persisted with business_id=0
    assert (
        db_session.query(AuditLog)
        .filter(AuditLog.action == "ALERT_RULE_UPDATED:HIGH_5XX_RATE", AuditLog.business_id == 0)
        .first()
        is not None
    )
    assert (
        db_session.query(AuditLog)
        .filter(AuditLog.action == "INCIDENT_CREATED", AuditLog.business_id == 0)
        .first()
        is not None
    )


def test_notification_deduplication_and_smtp_failure_handling(db_session, monkeypatch):
    _clear_alert_state(db_session)
    monkeypatch.setattr(settings, "PLATFORM_ALERT_EMAILS", "oncall@bandhsetu.com")
    monkeypatch.setattr(settings, "SMTP_USER", "bot@bandhsetu.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy")

    def _fail_smtp(*args, **kwargs):
        return False, "SMTPConnectionError: simulated timeout"

    monkeypatch.setattr(NotificationService, "_send_smtp_alert_email", staticmethod(_fail_smtp))

    NotificationService.notify_alert(
        db_session,
        alert_id=None,
        alert_key="DB_UNAVAILABLE",
        severity="CRITICAL",
        title="DB Down",
        sanitized_message="Connection failed",
        cooldown_minutes=15,
    )
    db_session.commit()

    # Duplicate call within cooldown must not add extra notifications
    NotificationService.notify_alert(
        db_session,
        alert_id=None,
        alert_key="DB_UNAVAILABLE",
        severity="CRITICAL",
        title="DB Down",
        sanitized_message="Connection failed",
        cooldown_minutes=15,
    )
    db_session.commit()

    rows = db_session.query(PlatformNotification).all()
    assert len(rows) == 2  # 1 dashboard + 1 failed email
    email_row = [r for r in rows if r.channel == "email"][0]
    assert email_row.delivery_status == "Failed"
    assert "simulated timeout" in (email_row.failure_reason or "")


def test_concurrent_evaluator_lease_blocks_second_worker(db_session):
    _clear_alert_state(db_session)
    c1 = PlatformTelemetryCollector()
    c1.instance_id = "worker-alpha"
    c2 = PlatformTelemetryCollector()
    c2.instance_id = "worker-beta"

    assert c1.acquire_evaluator_lease(db_session, lease_seconds=50) is True
    assert c2.acquire_evaluator_lease(db_session, lease_seconds=50) is False
