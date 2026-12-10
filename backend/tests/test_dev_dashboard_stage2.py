import os

os.environ["TESTING"] = "1"

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.security import hash_password
from app.core.telemetry import PlatformTelemetryCollector, sanitize_error_message, telemetry
from app.database.session import SessionLocal
from app.main import app
from app.models.audit_log import AuditLog
from app.models.platform_user import PLATFORM_DEVELOPER_ROLE, PLATFORM_OWNER_ROLE, PlatformUser
from app.models.telemetry import (
    PlatformAlert,
    TelemetryErrorEvent,
    TelemetryHealthCheck,
    TelemetryMetricBucket,
)


@pytest.fixture
def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _login_platform_user(client: TestClient, db_session, email: str, role: str, perms: list[str]) -> str:
    user = db_session.query(PlatformUser).filter(PlatformUser.email == email).first()
    if not user:
        user = PlatformUser(
            email=email,
            full_name=f"Stage2 {role}",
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
    return tok


def test_error_sanitization_strips_secrets_and_pii():
    raw = (
        "Failed connecting postgresql://admin:supersecret@db.internal:5432/bandhsetu "
        "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc.def "
        "user=owner@example.com phone=+919876543210 otp=123456 password=MyPass123"
    )
    cleaned = sanitize_error_message(raw)
    assert "supersecret" not in cleaned
    assert "eyJhbGciOi" not in cleaned
    assert "owner@example.com" not in cleaned
    assert "9876543210" not in cleaned
    assert "123456" not in cleaned
    assert "MyPass123" not in cleaned
    assert "[REDACTED]" in cleaned


def test_persistence_across_restart_and_multi_instance_aggregation(db_session):
    """Persisted buckets survive collector reset and aggregate cleanly across multiple instances."""
    db_session.query(TelemetryMetricBucket).delete()
    db_session.commit()

    c1 = PlatformTelemetryCollector()
    c1.instance_id = f"worker-1-{uuid.uuid4().hex[:6]}"
    c2 = PlatformTelemetryCollector()
    c2.instance_id = f"worker-2-{uuid.uuid4().hex[:6]}"

    for i in range(12):
        c1.record_request("GET", "/api/v1/inventory/items", 200, 25.0 + i)
    for i in range(10):
        c2.record_request("GET", "/api/v1/inventory/items", 200, 40.0 + i)
    c2.record_request("POST", "/api/v1/orders", 500, 120.0, trace_id="tr-multi-1", error_type="OrderError")

    assert c1.flush_to_db(db_session) is True
    assert c2.flush_to_db(db_session) is True

    # Simulate process restart by resetting global in-memory buffers
    telemetry._pending_buckets.clear()
    telemetry._pending_errors.clear()

    ts = datetime.now().strftime("%H%M%S%f")
    with TestClient(app) as client:
        owner_tok = _login_platform_user(
            client, db_session, f"stage2_owner_{ts}@bandhsetu.com", PLATFORM_OWNER_ROLE, []
        )
        res = client.get(
            "/api/v1/platform/telemetry/performance?range=1h",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["request_count"] >= 23
        assert body["total_5xx"] >= 1
        assert body["p95_response_time_ms"] is not None
        assert len(body["time_series"]) >= 1

        # Invalid range should be rejected
        bad = client.get(
            "/api/v1/platform/telemetry/performance?range=999d",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert bad.status_code == 422


def test_p95_returns_none_when_insufficient_samples(db_session):
    db_session.query(TelemetryMetricBucket).delete()
    db_session.commit()
    telemetry._pending_buckets.clear()

    c = PlatformTelemetryCollector()
    c.instance_id = f"p95-small-{uuid.uuid4().hex[:6]}"
    for _ in range(5):
        c.record_request("GET", "/api/v1/ping", 200, 10.0)
    assert c.flush_to_db(db_session) is True

    ts = datetime.now().strftime("%H%M%S%f")
    with TestClient(app) as client:
        owner_tok = _login_platform_user(
            client, db_session, f"stage2_p95_{ts}@bandhsetu.com", PLATFORM_OWNER_ROLE, []
        )
        res = client.get(
            "/api/v1/platform/telemetry/performance?range=1h",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert res.status_code == 200
        assert res.json()["p95_response_time_ms"] is None


def test_telemetry_db_failure_isolation():
    """Broken DB session during flush must never raise an exception."""
    class BrokenDB:
        def query(self, *args, **kwargs):
            raise RuntimeError("Simulated DB outage")
        def rollback(self):
            pass

    c = PlatformTelemetryCollector()
    c.record_request("GET", "/api/v1/health", 200, 5.0)
    ok = c.flush_to_db(db=BrokenDB())
    assert ok is False


def test_retention_cleanup_deletes_only_expired_rows(db_session):
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    old_dt = now_naive - timedelta(days=45)
    fresh_dt = now_naive - timedelta(hours=1)

    db_session.add(
        TelemetryMetricBucket(
            bucket_start=old_dt,
            instance_id="old-inst",
            endpoint="GET /old",
            request_count=3,
            total_latency_ms=30.0,
            max_latency_ms=10.0,
            latency_samples_json="[10.0]",
        )
    )
    db_session.add(
        TelemetryMetricBucket(
            bucket_start=fresh_dt,
            instance_id="fresh-inst",
            endpoint="GET /fresh",
            request_count=2,
            total_latency_ms=20.0,
            max_latency_ms=10.0,
            latency_samples_json="[10.0]",
        )
    )
    db_session.add(
        TelemetryHealthCheck(checked_at=old_dt, status="healthy", db_connected=True, db_latency_ms=1.0)
    )
    db_session.add(
        TelemetryHealthCheck(checked_at=fresh_dt, status="healthy", db_connected=True, db_latency_ms=1.0)
    )
    db_session.commit()

    stats = telemetry.prune_old_telemetry(db_session)
    assert stats["buckets_deleted"] >= 1
    assert stats["health_checks_deleted"] >= 1
    assert (
        db_session.query(TelemetryMetricBucket)
        .filter(TelemetryMetricBucket.instance_id == "fresh-inst")
        .count()
        == 1
    )
    assert (
        db_session.query(TelemetryMetricBucket)
        .filter(TelemetryMetricBucket.instance_id == "old-inst")
        .count()
        == 0
    )


def test_alerts_deduplication_resolution_audit_and_permissions(db_session):
    db_session.query(TelemetryMetricBucket).delete()
    db_session.query(TelemetryErrorEvent).delete()
    db_session.query(PlatformAlert).delete()
    db_session.commit()

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    bucket_dt = now_naive.replace(second=0, microsecond=0)
    db_session.add(
        TelemetryMetricBucket(
            bucket_start=bucket_dt,
            instance_id=f"alert-inst-{uuid.uuid4().hex[:6]}",
            endpoint="POST /api/v1/failing",
            request_count=20,
            total_latency_ms=400.0,
            max_latency_ms=50.0,
            latency_samples_json="[20.0]",
            status_2xx=10,
            status_5xx=10,  # 50% error rate > 5% threshold
        )
    )
    db_session.commit()

    c = PlatformTelemetryCollector()
    created = c.evaluate_alerts(db_session)
    assert created >= 1

    active = (
        db_session.query(PlatformAlert)
        .filter(
            PlatformAlert.alert_key == "HIGH_5XX_RATE",
            PlatformAlert.status.in_(["Active", "Triggered"]),
        )
        .all()
    )
    assert len(active) == 1

    # Re-evaluating should deduplicate, not create a duplicate Active/Triggered row
    c.evaluate_alerts(db_session)
    active_after = (
        db_session.query(PlatformAlert)
        .filter(
            PlatformAlert.alert_key == "HIGH_5XX_RATE",
            PlatformAlert.status.in_(["Active", "Triggered"]),
        )
        .all()
    )
    assert len(active_after) == 1

    # Audit log recorded with business_id=0
    audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.action == "ALERT_TRIGGERED:HIGH_5XX_RATE", AuditLog.business_id == 0)
        .first()
    )
    assert audit is not None

    # Permission enforcement on /alerts
    ts = datetime.now().strftime("%H%M%S%f")
    with TestClient(app) as client:
        dev_no_logs = _login_platform_user(
            client, db_session, f"stage2_dev_nologs_{ts}@bandhsetu.com", PLATFORM_DEVELOPER_ROLE, ["health:read"]
        )
        r_denied = client.get(
            "/api/v1/platform/telemetry/alerts",
            headers={"Authorization": f"Bearer {dev_no_logs}"},
        )
        assert r_denied.status_code == 403

        dev_logs = _login_platform_user(
            client, db_session, f"stage2_dev_logs_{ts}@bandhsetu.com", PLATFORM_DEVELOPER_ROLE, ["logs:read"]
        )
        r_ok = client.get(
            "/api/v1/platform/telemetry/alerts",
            headers={"Authorization": f"Bearer {dev_logs}"},
        )
        assert r_ok.status_code == 200
        assert len(r_ok.json()["active_alerts"]) >= 1

    # Clearing condition auto-resolves alert
    db_session.query(TelemetryMetricBucket).delete()
    db_session.commit()
    c.evaluate_alerts(db_session)
    resolved = (
        db_session.query(PlatformAlert)
        .filter(PlatformAlert.alert_key == "HIGH_5XX_RATE", PlatformAlert.status == "Resolved")
        .first()
    )
    assert resolved is not None


def test_public_health_minimal_and_platform_health_monitoring_note(db_session):
    ts = datetime.now().strftime("%H%M%S%f")
    with TestClient(app) as client:
        pub = client.get("/api/v1/health")
        assert pub.status_code == 200
        text_body = pub.text.lower()
        assert "postgresql" not in text_body
        assert "secret" not in text_body
        assert "traceback" not in text_body

        telemetry.flush_to_db(db_session)

        owner_tok = _login_platform_user(
            client, db_session, f"stage2_hc_{ts}@bandhsetu.com", PLATFORM_OWNER_ROLE, []
        )
        plat_hc = client.get(
            "/api/v1/platform/telemetry/health",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert plat_hc.status_code == 200
        hdata = plat_hc.json()
        assert hdata["external_monitor_configured"] is False
        assert hdata["internal_checks_last_24h"]["total"] >= 1
