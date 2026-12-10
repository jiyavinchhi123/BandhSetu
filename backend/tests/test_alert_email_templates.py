import os

os.environ["TESTING"] = "1"

from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.core.rate_limiter import limiter
from app.core.telemetry import PlatformTelemetryCollector
from app.database.indexes import ensure_multi_tenant_schema
from app.database.session import SessionLocal, engine
from app.models.telemetry import (
    PlatformAlert,
    PlatformIncident,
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


def test_infrastructure_alert_email_templates_and_xss_safety(monkeypatch):
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.bandhsetu.com/")

    # 1. WARNING + REOPENED with linked Incident ID
    sub_warn, html_warn, text_warn, url_warn = NotificationService.build_infrastructure_alert_email(
        severity="WARNING",
        incident_status="REOPENED",
        title="[Reopened] Elevated API <Latency>",
        summary="API p95 latency exceeded 500ms.",
        service="Backend API",
        metric="API p95 Latency",
        current_value="3407.9 ms",
        threshold="500 ms",
        environment="Production",
        detected_at_ist="10 Dec 2026, 01:35 PM IST",
        incident_ref="INC-001",
        incident_id=1,
        recommended_action="Investigate API performance and database response times.",
    )
    assert sub_warn == "[BandhSetu] WARNING: Elevated API <Latency>"
    assert "[Reopened]" not in sub_warn
    assert url_warn == "https://app.bandhsetu.com/dev-console/incidents/1"
    assert "#A50D3D" in html_warn
    assert "WARNING" in html_warn
    assert "REOPENED" in html_warn
    assert "Elevated API &lt;Latency&gt;" in html_warn
    assert "3407.9 ms" in html_warn
    assert "500 ms" in html_warn
    assert "INC-001" in html_warn
    assert "Open Developer Console" in html_warn
    assert "BandhSetu Monitoring System" in html_warn
    assert "https://app.bandhsetu.com/dev-console/incidents/1" in text_warn

    # 2. CRITICAL + NEW without linked Incident ID -> links to /dev-console/alerts
    sub_crit, html_crit, _, url_crit = NotificationService.build_infrastructure_alert_email(
        severity="CRITICAL",
        incident_status="NEW",
        title="Backend Server Unavailable",
        summary="Service unavailable.",
        service="Backend API",
        metric="Service Availability",
        current_value="Down",
        threshold="Healthy",
        environment="Production",
        detected_at_ist="10 Dec 2026, 02:00 PM IST",
        incident_ref="ALT-007",
        incident_id=None,
        recommended_action="Check backend server process.",
    )
    assert sub_crit == "[BandhSetu] CRITICAL: Backend Server Unavailable"
    assert url_crit == "https://app.bandhsetu.com/dev-console/alerts"
    assert "CRITICAL" in html_crit
    assert "NEW" in html_crit

    # 3. RECOVERED + RESOLVED
    sub_rec, html_rec, text_rec, url_rec = NotificationService.build_infrastructure_alert_email(
        severity="RECOVERED",
        incident_status="RESOLVED",
        title="Backend Server Operational",
        summary="Backend health checks are passing.",
        service="Backend API",
        metric="Service Availability",
        current_value="Operational",
        threshold="Healthy",
        environment="Production",
        detected_at_ist="10 Dec 2026, 02:10 PM IST",
        incident_ref="INC-001",
        incident_id=1,
        recommended_action="No further action required.",
    )
    assert sub_rec == "[BandhSetu] RECOVERED: Backend Server Operational"
    assert "RESOLVED" in html_rec
    assert "RESOLVED" in text_rec
    assert url_rec == "https://app.bandhsetu.com/dev-console/incidents/1"


def test_alert_lifecycle_new_reopened_recovered_emails_use_db_incident_links(db_session, monkeypatch):
    db_session.query(PlatformIncident).delete()
    db_session.query(PlatformNotification).delete()
    db_session.query(PlatformNotificationSettings).delete()
    db_session.query(PlatformAlert).delete()
    db_session.query(TelemetryMetricBucket).delete()
    db_session.commit()

    monkeypatch.setattr(settings, "SMTP_USER", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "bandhsetu27@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy_pass")
    monkeypatch.setattr(settings, "PLATFORM_ALERT_EMAILS", "owner.alerts@bandhsetu.com")
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.bandhsetu.com")

    captured = []

    def _mock_smtp(to_email, severity, title, msg, notification_type="ALERT", **kwargs):
        captured.append(
            {
                "to": to_email,
                "severity": severity,
                "subject": kwargs.get("custom_subject"),
                "html": kwargs.get("custom_html", ""),
                "text": kwargs.get("custom_text", ""),
                "type": notification_type,
            }
        )
        return True, None

    monkeypatch.setattr(NotificationService, "_send_smtp_alert_email", staticmethod(_mock_smtp))

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    db_session.add(
        TelemetryMetricBucket(
            bucket_start=now_naive.replace(second=0, microsecond=0),
            instance_id="alert-tpl-1",
            endpoint="POST /api/v1/test",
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
    assert len(captured) == 1
    assert captured[0]["subject"].startswith("[BandhSetu] ")
    assert "NEW" in captured[0]["html"]
    assert "https://app.bandhsetu.com/dev-console/alerts" in captured[0]["html"]

    # Link an incident to the alert, resolve, and verify RECOVERED links directly to that incident
    alert_row = db_session.query(PlatformAlert).first()
    inc = PlatformIncident(
        title=alert_row.title,
        severity=alert_row.severity,
        status="Open",
        source_alert_id=alert_row.id,
    )
    db_session.add(inc)
    db_session.commit()
    db_session.refresh(inc)

    db_session.query(TelemetryMetricBucket).delete()
    db_session.commit()
    c.evaluate_alerts(db_session)
    assert len(captured) == 2
    assert captured[1]["subject"].startswith("[BandhSetu] RECOVERED:")
    assert "RESOLVED" in captured[1]["html"]
    assert f"https://app.bandhsetu.com/dev-console/incidents/{inc.id}" in captured[1]["html"]

    # Expire cooldown, re-trigger condition -> REOPENED email linked to the same incident
    alert_row.resolved_at = now_naive - timedelta(hours=2)
    db_session.add(
        TelemetryMetricBucket(
            bucket_start=now_naive.replace(second=0, microsecond=0),
            instance_id="alert-tpl-1",
            endpoint="POST /api/v1/test",
            request_count=20,
            total_latency_ms=200.0,
            max_latency_ms=20.0,
            latency_samples_json="[10.0]",
            status_2xx=10,
            status_5xx=10,
        )
    )
    db_session.commit()
    c.evaluate_alerts(db_session)
    assert len(captured) == 3
    assert "REOPENED" in captured[2]["html"]
    assert "[Reopened]" not in captured[2]["subject"]
    assert f"https://app.bandhsetu.com/dev-console/incidents/{inc.id}" in captured[2]["html"]
