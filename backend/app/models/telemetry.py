from datetime import datetime
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from app.database.session import Base


class TelemetryMetricBucket(Base):
    """
    5-minute time-bucketed API telemetry aggregated per (bucket_start, instance_id, endpoint).
    Supports concurrent uvicorn workers / multiple backend instances without lock contention.
    """
    __tablename__ = "telemetry_metric_buckets"
    __table_args__ = (
        UniqueConstraint("bucket_start", "instance_id", "endpoint", name="uq_telemetry_bucket_inst_ep"),
    )

    id = Column(Integer, primary_key=True, index=True)
    bucket_start = Column(DateTime, nullable=False, index=True)
    instance_id = Column(String(64), nullable=False, index=True)
    endpoint = Column(String(255), nullable=False, index=True)

    request_count = Column(Integer, default=0, nullable=False)
    total_latency_ms = Column(Float, default=0.0, nullable=False)
    max_latency_ms = Column(Float, default=0.0, nullable=False)
    # Bounded JSON array of sampled latencies (max 50 per bucket) for p95 calculation
    latency_samples_json = Column(Text, nullable=False, default="[]")

    status_2xx = Column(Integer, default=0, nullable=False)
    status_3xx = Column(Integer, default=0, nullable=False)
    status_4xx = Column(Integer, default=0, nullable=False)
    status_5xx = Column(Integer, default=0, nullable=False)


class TelemetryErrorEvent(Base):
    """
    Grouped, redacted application errors. Never stores passwords, OTPs, JWTs,
    cookies, request bodies, or customer PII.
    """
    __tablename__ = "telemetry_error_events"

    id = Column(Integer, primary_key=True, index=True)
    fingerprint = Column(String(64), unique=True, index=True, nullable=False)
    error_type = Column(String(120), nullable=False)
    sanitized_message = Column(String(500), nullable=False)
    endpoint = Column(String(255), nullable=False, index=True)
    http_status = Column(Integer, nullable=False, default=500)
    last_trace_id = Column(String(64), nullable=True)
    occurrence_count = Column(Integer, default=1, nullable=False)
    first_seen_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_seen_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class TelemetryHealthCheck(Base):
    """
    Records periodic /health check outcomes for internal availability tracking.
    """
    __tablename__ = "telemetry_health_checks"

    id = Column(Integer, primary_key=True, index=True)
    checked_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    status = Column(String(30), nullable=False)  # "healthy", "degraded"
    db_connected = Column(Boolean, nullable=False, default=True)
    db_latency_ms = Column(Float, nullable=False, default=0.0)


class PlatformAlert(Base):
    """
    Persistent operational alert lifecycle: Triggered -> Acknowledged -> Resolved -> Reopened.
    (Also recognizes legacy Stage 2 'Active' status as active/triggered.)
    """
    __tablename__ = "platform_alerts"

    id = Column(Integer, primary_key=True, index=True)
    alert_key = Column(String(100), nullable=False, index=True)
    severity = Column(String(20), nullable=False, default="WARNING")  # WARNING, CRITICAL
    status = Column(String(20), nullable=False, default="Triggered", index=True)  # Triggered, Acknowledged, Resolved, Reopened
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    metric_value = Column(Float, nullable=True)
    threshold_value = Column(Float, nullable=True)

    occurrence_count = Column(Integer, default=1, nullable=False)
    triggered_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    last_seen_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    acknowledged_by_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    acknowledged_at = Column(DateTime, nullable=True)

    resolved_by_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    resolution_note = Column(Text, nullable=True)

    reopened_count = Column(Integer, default=0, nullable=False)
    reopened_at = Column(DateTime, nullable=True)

    related_trace_id = Column(String(64), nullable=True)
    related_error_fingerprint = Column(String(64), nullable=True)


class AlertRuleConfig(Base):
    """
    Owner-configurable operational alert thresholds and evaluation windows.
    """
    __tablename__ = "platform_alert_rules"

    id = Column(Integer, primary_key=True, index=True)
    rule_key = Column(String(100), unique=True, nullable=False, index=True)
    display_name = Column(String(120), nullable=False)
    description = Column(String(500), nullable=False)
    severity = Column(String(20), nullable=False, default="WARNING")
    enabled = Column(Boolean, default=True, nullable=False)
    threshold_value = Column(Float, nullable=False)
    evaluation_window_minutes = Column(Integer, default=15, nullable=False)
    min_sample_count = Column(Integer, default=10, nullable=False)
    consecutive_failures_required = Column(Integer, default=1, nullable=False)
    cooldown_minutes = Column(Integer, default=15, nullable=False)
    updated_by_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class PlatformIncident(Base):
    """
    Production incident workflow: Open -> Investigating -> Mitigated -> Resolved.
    Enforces at most one incident per source_alert_id via unique constraint.
    """
    __tablename__ = "platform_incidents"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    severity = Column(String(20), nullable=False, default="CRITICAL")
    status = Column(String(30), nullable=False, default="Open", index=True)  # Open, Investigating, Mitigated, Resolved

    source_alert_id = Column(Integer, ForeignKey("platform_alerts.id", ondelete="SET NULL"), unique=True, nullable=True)
    assigned_to_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)

    root_cause = Column(Text, nullable=True)
    resolution_summary = Column(Text, nullable=True)

    started_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    acknowledged_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class PlatformIncidentNote(Base):
    """
    Chronological internal investigation notes on a PlatformIncident.
    """
    __tablename__ = "platform_incident_notes"

    id = Column(Integer, primary_key=True, index=True)
    incident_id = Column(Integer, ForeignKey("platform_incidents.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    note = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class PlatformNotification(Base):
    """
    Deduplicated platform notification delivery log (dashboard + optional SMTP email)
    with retry tracking and recovery support.
    """
    __tablename__ = "platform_notifications"

    id = Column(Integer, primary_key=True, index=True)
    alert_id = Column(Integer, ForeignKey("platform_alerts.id", ondelete="SET NULL"), nullable=True, index=True)
    incident_id = Column(Integer, ForeignKey("platform_incidents.id", ondelete="SET NULL"), nullable=True)
    notification_type = Column(String(30), nullable=False, default="ALERT")  # ALERT, RECOVERY, SECURITY, BACKUP, CRASH, TEST
    channel = Column(String(30), nullable=False)  # dashboard, email
    recipient = Column(String(255), nullable=False)
    dedup_key = Column(String(120), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    delivery_status = Column(String(30), nullable=False, default="Delivered")  # Delivered, Retrying, Failed, Skipped
    failure_reason = Column(Text, nullable=True)
    retry_count = Column(Integer, default=0, nullable=False)
    max_retries = Column(Integer, default=3, nullable=False)
    next_retry_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    sent_at = Column(DateTime, nullable=True)


class PlatformNotificationSettings(Base):
    """
    Owner-configurable notification preferences, cooldowns, retries, and external monitor metadata.
    """
    __tablename__ = "platform_notification_settings"

    id = Column(Integer, primary_key=True, index=True)
    email_enabled = Column(Boolean, default=True, nullable=False)
    min_severity = Column(String(20), default="WARNING", nullable=False)  # WARNING, CRITICAL
    notify_on_recovery = Column(Boolean, default=True, nullable=False)
    notify_on_security_incidents = Column(Boolean, default=True, nullable=False)
    notify_on_backup_failures = Column(Boolean, default=True, nullable=False)
    notify_on_backend_crashes = Column(Boolean, default=True, nullable=False)
    cooldown_minutes = Column(Integer, default=15, nullable=False)
    max_retries = Column(Integer, default=3, nullable=False)

    external_monitor_enabled = Column(Boolean, default=False, nullable=False)
    external_monitor_provider = Column(String(100), default="GitHub Actions Uptime Monitor", nullable=False)
    external_monitor_url = Column(String(500), nullable=True)
    last_external_check_at = Column(DateTime, nullable=True)

    # Owner-configured SMTP credentials (encrypted at rest via Fernet)
    smtp_host = Column(String(255), nullable=True)
    smtp_port = Column(Integer, nullable=True)
    smtp_user = Column(String(255), nullable=True)
    smtp_password_encrypted = Column(Text, nullable=True)
    smtp_from_email = Column(String(255), nullable=True)
    smtp_from_name = Column(String(120), nullable=True)
    smtp_tls = Column(Boolean, nullable=True)

    updated_by_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class PlatformNotificationRecipient(Base):
    """
    Managed list of Platform Owner / on-call email recipients for SMTP alerts.
    """
    __tablename__ = "platform_notification_recipients"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    label = Column(String(120), nullable=False, default="Platform Owner")
    is_active = Column(Boolean, default=True, nullable=False)
    min_severity = Column(String(20), default="WARNING", nullable=False)  # WARNING, CRITICAL
    added_by_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class PlatformEvaluatorLock(Base):
    """
    Single-row DB lease ensuring multi-worker deployments (--workers 2) evaluate alerts
    without racing or generating duplicate alert storms.
    """
    __tablename__ = "platform_evaluator_locks"

    lock_key = Column(String(64), primary_key=True)
    holder_instance_id = Column(String(64), nullable=False)
    lease_until = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)
