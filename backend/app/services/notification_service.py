import html
import logging
import os
import smtplib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.session import SessionLocal
from app.models.platform_user import PLATFORM_DEVELOPER_ROLE, PLATFORM_OWNER_ROLE, PlatformUser
from app.models.telemetry import (
    PlatformAlert,
    PlatformIncident,
    PlatformNotification,
    PlatformNotificationSettings,
)
from app.services.email_service import EmailService
from app.utils.formatters import format_ist_datetime

logger = logging.getLogger("bandhsetu.services.notifications")

_async_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bandhsetu-notify")


def _sanitize_smtp_error(raw: Optional[str]) -> str:
    if not raw:
        return "SMTP delivery failed"
    msg = str(raw)
    for sec in (settings.SMTP_PASSWORD, settings.JWT_SECRET_KEY):
        if sec and sec in msg:
            msg = msg.replace(sec, "[REDACTED]")
    return msg[:450]


class NotificationService:
    """
    Production-ready Google Gmail SMTP (smtp.gmail.com:587 STARTTLS) & Dashboard
    Notification Service for BandhSetu Dev Console.
    - Reads SMTP credentials exclusively from environment variables.
    - Sends notifications to registered active Platform Owner email address(es).
    - Supports async non-blocking dispatch, duplicate suppression, retries, and recovery emails.
    """

    @staticmethod
    def get_or_create_settings(db: Session) -> PlatformNotificationSettings:
        row = db.query(PlatformNotificationSettings).first()
        if not row:
            row = PlatformNotificationSettings(
                email_enabled=True,
                min_severity="WARNING",
                notify_on_recovery=True,
                notify_on_security_incidents=True,
                notify_on_backup_failures=True,
                notify_on_backend_crashes=True,
                cooldown_minutes=int(settings.ALERT_COOLDOWN_MINUTES),
                max_retries=3,
                external_monitor_enabled=False,
                external_monitor_provider="GitHub Actions Uptime Monitor",
            )
            db.add(row)
            db.commit()
            db.refresh(row)
        return row

    @classmethod
    def resolve_smtp_config(cls, db: Optional[Session] = None) -> Dict[str, Any]:
        """Reads Gmail SMTP credentials strictly from environment settings."""
        configured = bool((settings.SMTP_USER or "").strip() and (settings.SMTP_PASSWORD or "").strip())
        sender = (settings.SMTP_FROM_EMAIL or settings.SMTP_USER or "").strip()
        return {
            "configured": configured,
            "host": settings.SMTP_HOST or "smtp.gmail.com",
            "port": int(settings.SMTP_PORT or 587),
            "user": (settings.SMTP_USER or "").strip() or None,
            "password": settings.SMTP_PASSWORD or None,
            "from_email": sender or None,
            "from_name": settings.SMTP_FROM_NAME or "BandhSetu Alerts",
            "tls": True,
        }

    @staticmethod
    def get_effective_recipients(db: Session, severity: str = "WARNING") -> List[str]:
        """
        Returns registered active Platform Owner email address(es) (plus optional
        PLATFORM_ALERT_EMAILS env override when explicitly set).
        """
        emails: List[str] = []
        seen = set()

        # Explicit env override (if set, e.g. for custom routing or tests)
        raw_env = (settings.PLATFORM_ALERT_EMAILS or "").strip()
        if raw_env:
            for item in raw_env.split(","):
                clean = item.strip().lower()
                if "@" in clean and clean not in seen:
                    seen.add(clean)
                    emails.append(clean)
            return emails

        # Registered active Platform Owners
        owners = (
            db.query(PlatformUser.email)
            .filter(
                PlatformUser.role == PLATFORM_OWNER_ROLE,
                PlatformUser.is_active == True,
                PlatformUser.is_locked == False,
            )
            .all()
        )
        for (owner_email,) in owners:
            clean = (owner_email or "").strip().lower()
            if "@" in clean and clean not in seen:
                seen.add(clean)
                emails.append(clean)

        return emails

    @staticmethod
    def get_company_registration_recipients(db: Session) -> List[str]:
        """
        Returns registered active Platform Developer email addresses for new company
        registration review notifications, plus Platform Owner(s) when
        NOTIFY_OWNER_ON_COMPANY_REG is enabled.
        """
        raw_env = (settings.PLATFORM_ALERT_EMAILS or "").strip()
        if raw_env:
            emails: List[str] = []
            seen = set()
            for item in raw_env.split(","):
                clean = item.strip().lower()
                if "@" in clean and clean not in seen:
                    seen.add(clean)
                    emails.append(clean)
            return emails

        emails: List[str] = []
        seen = set()

        devs = (
            db.query(PlatformUser.email)
            .filter(
                PlatformUser.role == PLATFORM_DEVELOPER_ROLE,
                PlatformUser.is_active == True,
                PlatformUser.is_locked == False,
            )
            .all()
        )
        for (dev_email,) in devs:
            clean = (dev_email or "").strip().lower()
            if "@" in clean and clean not in seen:
                seen.add(clean)
                emails.append(clean)

        if settings.NOTIFY_OWNER_ON_COMPANY_REG:
            owners = (
                db.query(PlatformUser.email)
                .filter(
                    PlatformUser.role == PLATFORM_OWNER_ROLE,
                    PlatformUser.is_active == True,
                    PlatformUser.is_locked == False,
                )
                .all()
            )
            for (owner_email,) in owners:
                clean = (owner_email or "").strip().lower()
                if "@" in clean and clean not in seen:
                    seen.add(clean)
                    emails.append(clean)

        return emails

    @staticmethod
    def _is_duplicate(db: Session, dedup_key: str, channel: str, cooldown_minutes: int) -> bool:
        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=max(1, cooldown_minutes))
        existing = (
            db.query(PlatformNotification)
            .filter(
                PlatformNotification.dedup_key == dedup_key,
                PlatformNotification.channel == channel,
                PlatformNotification.created_at >= cutoff,
            )
            .first()
        )
        return existing is not None

    @classmethod
    def _dispatch_notification(
        cls,
        db: Session,
        *,
        alert_id: Optional[int],
        incident_id: Optional[int] = None,
        notification_type: str,
        dedup_key: str,
        severity: str,
        title: str,
        sanitized_message: str,
        cooldown_minutes: Optional[int] = None,
        custom_html: Optional[str] = None,
        custom_text: Optional[str] = None,
        custom_subject: Optional[str] = None,
        alert_context: Optional[Dict[str, Any]] = None,
    ) -> None:
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        cfg = cls.get_or_create_settings(db)
        eff_cooldown = cooldown_minutes if cooldown_minutes is not None else cfg.cooldown_minutes

        # Resolve linked PlatformIncident from DB if not explicitly provided
        resolved_incident_id = incident_id
        if resolved_incident_id is None and alert_id is not None:
            linked_inc = (
                db.query(PlatformIncident.id)
                .filter(PlatformIncident.source_alert_id == alert_id)
                .first()
            )
            if linked_inc:
                resolved_incident_id = linked_inc[0]

        if custom_html is None and notification_type != "COMPANY_REGISTRATION":
            ctx = cls._resolve_alert_context(
                db,
                alert_id=alert_id,
                incident_id=resolved_incident_id,
                severity=severity,
                title=title,
                sanitized_message=sanitized_message,
                notification_type=notification_type,
                alert_context=alert_context,
            )
            custom_subject, custom_html, custom_text, _ = cls.build_infrastructure_alert_email(**ctx)

        # 1. Record deduplicated dashboard notification
        if not cls._is_duplicate(db, dedup_key, "dashboard", eff_cooldown):
            db.add(
                PlatformNotification(
                    alert_id=alert_id,
                    incident_id=resolved_incident_id,
                    notification_type=notification_type,
                    channel="dashboard",
                    recipient="platform-console",
                    dedup_key=dedup_key,
                    title=title[:255],
                    message=sanitized_message,
                    delivery_status="Delivered",
                    retry_count=0,
                    max_retries=0,
                    created_at=now_naive,
                    sent_at=now_naive,
                )
            )

        # 2. Check email enabled & SMTP env configuration
        if not cfg.email_enabled:
            return

        smtp_cfg = cls.resolve_smtp_config(db)
        if not smtp_cfg["configured"]:
            return

        if notification_type == "COMPANY_REGISTRATION":
            recipients = cls.get_company_registration_recipients(db)
        else:
            recipients = cls.get_effective_recipients(db, severity=severity)
        for email_addr in recipients:
            email_dedup = f"{dedup_key}:{email_addr}"
            if cls._is_duplicate(db, email_dedup, "email", eff_cooldown):
                continue

            extra_kwargs: Dict[str, Any] = {}
            if custom_html is not None:
                extra_kwargs["custom_html"] = custom_html
            if custom_text is not None:
                extra_kwargs["custom_text"] = custom_text
            if custom_subject is not None:
                extra_kwargs["custom_subject"] = custom_subject

            ok, err_msg = cls._send_smtp_alert_email(
                email_addr,
                severity,
                title,
                sanitized_message,
                notification_type=notification_type,
                smtp_cfg=smtp_cfg,
                **extra_kwargs,
            )
            max_r = max(0, int(cfg.max_retries))
            db.add(
                PlatformNotification(
                    alert_id=alert_id,
                    incident_id=resolved_incident_id,
                    notification_type=notification_type,
                    channel="email",
                    recipient=EmailService.mask_email(email_addr),
                    dedup_key=email_dedup,
                    title=title[:255],
                    message=sanitized_message,
                    delivery_status="Delivered" if ok else "Failed",
                    failure_reason=None if ok else _sanitize_smtp_error(err_msg),
                    retry_count=0,
                    max_retries=max_r,
                    next_retry_at=None if (ok or max_r == 0) else (now_naive + timedelta(minutes=2)),
                    created_at=now_naive,
                    sent_at=now_naive if ok else None,
                )
            )

    @classmethod
    def notify_alert(
        cls,
        db: Session,
        *,
        alert_id: Optional[int],
        alert_key: str,
        severity: str,
        title: str,
        sanitized_message: str,
        cooldown_minutes: int = 15,
        alert_context: Optional[Dict[str, Any]] = None,
    ) -> None:
        ctx = dict(alert_context or {})
        ctx.setdefault("alert_key", alert_key)
        status_tag = str(ctx.get("incident_status") or "NEW").lower()
        cls._dispatch_notification(
            db,
            alert_id=alert_id,
            notification_type="ALERT",
            dedup_key=f"alert:{alert_key}:{severity}:{status_tag}",
            severity=severity,
            title=title,
            sanitized_message=sanitized_message,
            cooldown_minutes=cooldown_minutes,
            alert_context=ctx,
        )

    @classmethod
    def notify_recovery(
        cls,
        db: Session,
        *,
        alert_id: Optional[int],
        alert_key: str,
        severity: str,
        title: str,
        sanitized_message: str,
        alert_context: Optional[Dict[str, Any]] = None,
    ) -> None:
        cfg = cls.get_or_create_settings(db)
        if not cfg.notify_on_recovery:
            return
        ctx = dict(alert_context or {})
        ctx.setdefault("alert_key", alert_key)
        ctx.setdefault("incident_status", "RESOLVED")
        cls._dispatch_notification(
            db,
            alert_id=alert_id,
            notification_type="RECOVERY",
            dedup_key=f"recovery:{alert_key}",
            severity="RECOVERED",
            title=title,
            sanitized_message=sanitized_message,
            cooldown_minutes=5,
            alert_context=ctx,
        )

    @classmethod
    def notify_event_async(
        cls,
        *,
        notification_type: str,
        event_key: str,
        severity: str,
        title: str,
        sanitized_message: str,
        custom_html: Optional[str] = None,
        custom_text: Optional[str] = None,
    ) -> None:
        """
        Fire-and-forget asynchronous dispatch so business requests and crash
        handlers never block on SMTP.
        """
        if os.environ.get("TESTING") == "1":
            db = SessionLocal()
            try:
                cls._dispatch_notification(
                    db,
                    alert_id=None,
                    notification_type=notification_type,
                    dedup_key=f"{notification_type.lower()}:{event_key}",
                    severity=severity,
                    title=title,
                    sanitized_message=sanitized_message,
                    custom_html=custom_html,
                    custom_text=custom_text,
                )
                db.commit()
            except Exception as exc:
                logger.warning(f"Async notification notice: {type(exc).__name__}")
                db.rollback()
            finally:
                db.close()
            return

        def _bg_task():
            db = SessionLocal()
            try:
                cls._dispatch_notification(
                    db,
                    alert_id=None,
                    notification_type=notification_type,
                    dedup_key=f"{notification_type.lower()}:{event_key}",
                    severity=severity,
                    title=title,
                    sanitized_message=sanitized_message,
                    custom_html=custom_html,
                    custom_text=custom_text,
                )
                db.commit()
            except Exception as exc:
                logger.warning(f"Background notification notice: {type(exc).__name__}")
                db.rollback()
            finally:
                db.close()

        _async_executor.submit(_bg_task)

    @classmethod
    def send_test_email(cls, db: Session, to_email: Optional[str] = None) -> Tuple[bool, Optional[str], str]:
        smtp_cfg = cls.resolve_smtp_config(db)
        if not smtp_cfg["configured"]:
            return False, "Gmail SMTP credentials are not configured in environment variables.", ""

        target = (to_email or "").strip().lower()
        if "@" not in target:
            recips = cls.get_effective_recipients(db)
            if not recips:
                return False, "No active Platform Owner email address found.", ""
            target = recips[0]

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        ok, err = cls._send_smtp_alert_email(
            target,
            "INFO",
            "BandhSetu Gmail SMTP Test Notification",
            "This is a verified test email confirming Google Gmail SMTP (smtp.gmail.com:587 STARTTLS) is operational for BandhSetu Dev Console.",
            notification_type="TEST",
            smtp_cfg=smtp_cfg,
        )
        db.add(
            PlatformNotification(
                alert_id=None,
                notification_type="TEST",
                channel="email",
                recipient=EmailService.mask_email(target),
                dedup_key=f"test:{now_naive.isoformat()}",
                title="BandhSetu Gmail SMTP Test Notification",
                message="Manual Gmail SMTP test email from /dev-console.",
                delivery_status="Delivered" if ok else "Failed",
                failure_reason=None if ok else _sanitize_smtp_error(err),
                retry_count=0,
                max_retries=0,
                created_at=now_naive,
                sent_at=now_naive if ok else None,
            )
        )
        db.commit()
        return ok, (None if ok else _sanitize_smtp_error(err)), EmailService.mask_email(target)

    @classmethod
    def process_pending_retries(cls, db: Session) -> int:
        smtp_cfg = cls.resolve_smtp_config(db)
        if not smtp_cfg["configured"]:
            return 0
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        due = (
            db.query(PlatformNotification)
            .filter(
                PlatformNotification.channel == "email",
                PlatformNotification.delivery_status == "Failed",
                PlatformNotification.next_retry_at != None,
                PlatformNotification.next_retry_at <= now_naive,
            )
            .limit(10)
            .all()
        )
        if not due:
            return 0

        all_recips = cls.get_effective_recipients(db)
        masked_map = {EmailService.mask_email(e): e for e in all_recips}
        processed = 0

        for row in due:
            target_email = masked_map.get(row.recipient)
            if not target_email:
                row.next_retry_at = None
                row.failure_reason = "Platform Owner recipient no longer active."
                continue

            row.retry_count += 1
            sev = "RECOVERED" if row.notification_type == "RECOVERY" else "CRITICAL"
            retry_ctx = cls._resolve_alert_context(
                db,
                alert_id=row.alert_id,
                incident_id=row.incident_id,
                severity=sev,
                title=row.title,
                sanitized_message=row.message,
                notification_type=row.notification_type,
            )
            r_sub, r_html, r_text, _ = cls.build_infrastructure_alert_email(**retry_ctx)
            ok, err = cls._send_smtp_alert_email(
                target_email,
                sev,
                row.title,
                row.message,
                notification_type=row.notification_type,
                smtp_cfg=smtp_cfg,
                custom_html=r_html,
                custom_text=r_text,
                custom_subject=r_sub,
            )
            if ok:
                row.delivery_status = "Delivered"
                row.sent_at = now_naive
                row.failure_reason = None
                row.next_retry_at = None
            else:
                row.failure_reason = _sanitize_smtp_error(err)
                if row.retry_count >= row.max_retries:
                    row.next_retry_at = None
                else:
                    delay_mins = 2 ** min(row.retry_count + 1, 5)
                    row.next_retry_at = now_naive + timedelta(minutes=delay_mins)
            processed += 1

        db.commit()
        return processed

    @staticmethod
    def _resolve_alert_context(
        db: Session,
        *,
        alert_id: Optional[int],
        incident_id: Optional[int],
        severity: str,
        title: str,
        sanitized_message: str,
        notification_type: str,
        alert_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Build structured incident context from DB records and optional overrides."""
        ctx = dict(alert_context or {})
        alert_row = db.query(PlatformAlert).filter(PlatformAlert.id == alert_id).first() if alert_id else None
        alert_key = ctx.get("alert_key") or (alert_row.alert_key if alert_row else None) or notification_type

        clean_title = (title or "Infrastructure Alert").strip()
        is_reopened_title = clean_title.lower().startswith("[reopened]")
        if is_reopened_title:
            clean_title = clean_title[len("[reopened]"):].strip()

        if notification_type == "RECOVERY" or severity == "RECOVERED":
            incident_status = "RESOLVED"
        elif ctx.get("incident_status"):
            incident_status = str(ctx["incident_status"]).upper()
        elif is_reopened_title or (alert_row and alert_row.status == "Reopened"):
            incident_status = "REOPENED"
        else:
            incident_status = "NEW"

        key_defaults = {
            "HIGH_LATENCY_P95": (
                "Backend API",
                "API p95 Latency",
                "ms",
                "Investigate API performance, check database response times, and identify the source of increased latency.",
            ),
            "HIGH_5XX_RATE": (
                "Backend API",
                "HTTP 5xx Error Rate",
                "%",
                "Inspect Error Monitoring for failing endpoints, recent deployments, or unhandled exceptions.",
            ),
            "DB_UNAVAILABLE": (
                "PostgreSQL Database",
                "Database Connectivity",
                "",
                "Verify database connectivity, pool saturation, and Supabase/PostgreSQL instance health.",
            ),
            "HEALTH_CHECK_FAILED": (
                "Uptime Monitor",
                "Consecutive Health Failures",
                " checks",
                "Check backend process availability, worker logs, and external uptime heartbeat status.",
            ),
            "REPEATED_ERRORS": (
                "Backend API",
                "Repeated Application Errors",
                " occurrences",
                "Review grouped error traces in Error Monitoring and deploy a fix for the recurring exception.",
            ),
            "TELEMETRY_LAG": (
                "Telemetry Pipeline",
                "Pending Metric Buffer",
                " items",
                "Verify background telemetry flush worker health and database write latency.",
            ),
            "BACKUP_FAILED": (
                "Backup Service",
                "Encrypted Backup SLA",
                "",
                "Inspect backup storage permissions, disk space, and recent backup job logs immediately.",
            ),
            "SECURITY": (
                "Security & Auth",
                "Security Event",
                "",
                "Review Platform Audit Logs and active sessions for unauthorized access or brute-force attempts.",
            ),
            "CRASH": (
                "Backend API",
                "Service Availability",
                "",
                "Inspect server crash diagnostics, recent stack traces, and restart status immediately.",
            ),
        }
        svc, metric_name, unit, default_action = key_defaults.get(
            alert_key,
            (
                "BandhSetu Platform",
                "Operational Health",
                "",
                "Open the BandhSetu Developer Console to inspect diagnostics, metrics, and active incidents.",
            ),
        )

        metric_val = ctx.get("current_value")
        if metric_val is None and alert_row is not None and alert_row.metric_value is not None:
            if alert_key == "DB_UNAVAILABLE":
                metric_val = "Healthy" if incident_status == "RESOLVED" else "Disconnected"
            elif alert_key == "BACKUP_FAILED":
                metric_val = "Healthy" if incident_status == "RESOLVED" else "Failed"
            else:
                metric_val = f"{alert_row.metric_value:.1f}{unit}" if unit in ("ms", "%") else f"{int(alert_row.metric_value)}{unit}"
        if metric_val is None:
            metric_val = "Operational" if incident_status == "RESOLVED" else "Abnormal"

        thresh_val = ctx.get("threshold")
        if thresh_val is None and alert_row is not None and alert_row.threshold_value is not None:
            if alert_key in ("DB_UNAVAILABLE", "BACKUP_FAILED"):
                thresh_val = "Connected / Healthy"
            else:
                thresh_val = f"{alert_row.threshold_value:g}{unit}"
        if thresh_val is None:
            thresh_val = "Configured SLA"

        incident_ref = f"INC-{incident_id:03d}" if incident_id else (f"ALT-{alert_id:03d}" if alert_id else "SYS-ALERT")
        env_label = (settings.ENVIRONMENT or "Production").strip().title()

        return {
            "severity": severity,
            "incident_status": incident_status,
            "title": clean_title,
            "summary": sanitized_message,
            "service": ctx.get("service") or svc,
            "metric": ctx.get("metric") or metric_name,
            "current_value": str(metric_val),
            "threshold": str(thresh_val),
            "environment": env_label,
            "detected_at_ist": format_ist_datetime(),
            "incident_ref": incident_ref,
            "incident_id": incident_id,
            "recommended_action": ctx.get("recommended_action") or default_action,
        }

    @classmethod
    def build_infrastructure_alert_email(
        cls,
        *,
        severity: str,
        incident_status: str,
        title: str,
        summary: str,
        service: str,
        metric: str,
        current_value: str,
        threshold: str,
        environment: str,
        detected_at_ist: str,
        incident_ref: str,
        incident_id: Optional[int] = None,
        recommended_action: str = "",
    ) -> Tuple[str, str, str, str]:
        """
        Builds a polished, mobile-friendly, maroon-branded SaaS incident email
        (HTML + plaintext fallback + Dev Console deep link) for WARNING, CRITICAL,
        REOPENED, and RECOVERED notifications.
        """
        sev_upper = (severity or "WARNING").strip().upper()
        status_upper = (incident_status or "NEW").strip().upper()
        is_recovery = sev_upper == "RECOVERED" or status_upper == "RESOLVED"

        clean_title = (title or "Infrastructure Alert").strip()
        if clean_title.lower().startswith("[reopened]"):
            clean_title = clean_title[len("[reopened]"):].strip()

        subject = (
            f"[BandhSetu] RECOVERED: {clean_title}"
            if is_recovery
            else f"[BandhSetu] {sev_upper}: {clean_title}"
        )

        base_url = (settings.FRONTEND_URL or "http://localhost:5173").strip().rstrip("/")
        console_url = (
            f"{base_url}/dev-console/incidents/{incident_id}"
            if incident_id
            else f"{base_url}/dev-console/alerts"
        )

        if is_recovery:
            subtitle = "This incident has recovered and been marked as resolved."
            status_bg, status_border, status_fg = "#ECFDF5", "#10B981", "#065F46"
            sev_bg, sev_fg = "#15803D", "#FFFFFF"
            val_color = "#15803D"
        elif status_upper == "REOPENED":
            subtitle = "An existing incident has been reopened."
            status_bg, status_border, status_fg = "#FFF7ED", "#EA580C", "#9A3412"
            sev_bg, sev_fg = ("#DC2626" if sev_upper == "CRITICAL" else "#D97706"), "#FFFFFF"
            val_color = "#DC2626"
        else:
            subtitle = "A new operational alert requires your attention."
            status_bg, status_border, status_fg = "#FEF2F2", "#EF4444", "#991B1B"
            sev_bg, sev_fg = ("#DC2626" if sev_upper == "CRITICAL" else "#D97706"), "#FFFFFF"
            val_color = "#DC2626"

        esc_title = html.escape(clean_title)
        esc_sev = html.escape(sev_upper)
        esc_status = html.escape(status_upper)
        esc_subtitle = html.escape(subtitle)
        esc_summary = html.escape(summary or "")
        esc_service = html.escape(service)
        esc_metric = html.escape(metric)
        esc_val = html.escape(current_value)
        esc_thresh = html.escape(threshold)
        esc_env = html.escape(environment)
        esc_time = html.escape(detected_at_ist)
        esc_ref = html.escape(incident_ref)
        esc_action = html.escape(recommended_action or "Open the Developer Console to review diagnostics.")
        esc_url = html.escape(console_url, quote=True)

        body_text = (
            "BANDHSETU - INFRASTRUCTURE & OPERATIONS\n"
            f"{clean_title} [{sev_upper}]\n"
            f"Incident Status: {status_upper}\n"
            f"Detection Timestamp (IST): {detected_at_ist}\n\n"
            "Hello Platform Owner,\n\n"
            f"{summary}\n\n"
            "Incident Details:\n"
            f"- Service: {service}\n"
            f"- Metric: {metric}\n"
            f"- Current Value: {current_value}\n"
            f"- Allowed Threshold: {threshold}\n"
            f"- Environment: {environment}\n"
            f"- Incident ID: {incident_ref}\n"
            f"- Incident Status: {status_upper}\n\n"
            "Recommended Action:\n"
            f"{recommended_action}\n\n"
            f"Open Developer Console: {console_url}\n\n"
            "BandhSetu Monitoring System · Automated notification · Please do not reply to this email."
        )

        body_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc_title} — BandhSetu</title>
</head>
<body style="margin:0; padding:0; background-color:#FFF9F6; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; color:#30232A;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#FFF9F6; padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:600px; width:100%; background-color:#FFFFFF; border:1px solid #F0E1E1; border-radius:16px; overflow:hidden; box-shadow:0 4px 16px rgba(48,35,42,0.06);">
          <!-- Maroon Header -->
          <tr>
            <td style="background-color:#A50D3D; padding:22px 24px; color:#FFFFFF;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                <tr>
                  <td style="vertical-align:top;">
                    <p style="margin:0 0 6px; font-size:11px; font-weight:700; letter-spacing:1.2px; text-transform:uppercase; color:#FCE7EE;">
                      BANDHSETU &middot; INFRASTRUCTURE &amp; OPERATIONS
                    </p>
                    <h1 style="margin:0 0 6px; font-size:21px; line-height:1.25; font-weight:700; color:#FFFFFF;">
                      {esc_title}
                    </h1>
                    <p style="margin:0; font-size:13px; color:#FCE7EE;">
                      {esc_subtitle}
                    </p>
                  </td>
                  <td align="right" style="vertical-align:top; padding-left:12px;">
                    <span style="display:inline-block; background-color:{sev_bg}; color:{sev_fg}; padding:4px 11px; border-radius:999px; font-size:11px; font-weight:700; letter-spacing:0.6px; white-space:nowrap;">
                      {esc_sev}
                    </span>
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          <!-- Status Bar -->
          <tr>
            <td style="padding:14px 24px; border-bottom:1px solid #F0E1E1; background-color:#FFFDFC;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                <tr>
                  <td style="font-size:13px; font-weight:700; color:#30232A;">Incident Status</td>
                  <td align="right">
                    <span style="display:inline-block; background-color:{status_bg}; border:1px solid {status_border}; color:{status_fg}; padding:3px 10px; border-radius:999px; font-size:11px; font-weight:700; letter-spacing:0.6px;">
                      {esc_status}
                    </span>
                  </td>
                </tr>
                <tr>
                  <td colspan="2" style="padding-top:4px; font-size:12px; color:#786773;">
                    {esc_time}
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          <!-- Main Body -->
          <tr>
            <td style="padding:24px;">
              <p style="margin:0 0 10px; font-size:15px; font-weight:700; color:#30232A;">
                Hello Platform Owner,
              </p>
              <p style="margin:0 0 20px; font-size:14px; line-height:1.6; color:#5A4A52;">
                {esc_summary}
              </p>

              <!-- Incident Details Card -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#FFF9F6; border:1px solid #F0E1E1; border-radius:12px; margin-bottom:20px;">
                <tr>
                  <td colspan="2" style="padding:13px 16px 10px; border-bottom:1px solid #F0E1E1; font-size:13px; font-weight:700; color:#30232A;">
                    Incident Details
                  </td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; width:44%; border-bottom:1px solid #F6EBEB;">Service</td>
                  <td align="right" style="padding:10px 16px; font-size:13px; font-weight:600; color:#30232A; border-bottom:1px solid #F6EBEB;">{esc_service}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; border-bottom:1px solid #F6EBEB;">Metric</td>
                  <td align="right" style="padding:10px 16px; font-size:13px; font-weight:600; color:#30232A; border-bottom:1px solid #F6EBEB;">{esc_metric}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; border-bottom:1px solid #F6EBEB;">Current Value</td>
                  <td align="right" style="padding:10px 16px; font-size:14px; font-weight:700; color:{val_color}; border-bottom:1px solid #F6EBEB;">{esc_val}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; border-bottom:1px solid #F6EBEB;">Allowed Threshold</td>
                  <td align="right" style="padding:10px 16px; font-size:13px; font-weight:600; color:#30232A; border-bottom:1px solid #F6EBEB;">{esc_thresh}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; border-bottom:1px solid #F6EBEB;">Environment</td>
                  <td align="right" style="padding:10px 16px; font-size:13px; font-weight:600; color:#30232A; border-bottom:1px solid #F6EBEB;">{esc_env}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773;">Incident ID</td>
                  <td align="right" style="padding:10px 16px; font-size:13px; font-weight:700; font-family:monospace; color:#A50D3D;">{esc_ref}</td>
                </tr>
              </table>

              <!-- Recommended Action -->
              <p style="margin:0 0 6px; font-size:14px; font-weight:700; color:#30232A;">
                Recommended Action
              </p>
              <p style="margin:0 0 18px; font-size:13px; line-height:1.55; color:#5A4A52;">
                {esc_action}
              </p>

              <!-- CTA Button -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-bottom:12px;">
                <tr>
                  <td align="center" style="border-radius:10px; background-color:#A50D3D;">
                    <a href="{esc_url}" target="_blank" rel="noopener noreferrer" style="display:block; padding:13px 20px; font-size:14px; font-weight:700; color:#FFFFFF; text-decoration:none; border-radius:10px;">
                      Open Developer Console &rarr;
                    </a>
                  </td>
                </tr>
              </table>
              <p style="margin:0; text-align:center; font-size:12px; color:#786773;">
                Review incident details, monitoring metrics and available actions.
              </p>
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td align="center" style="padding:16px 24px; background-color:#FFF9F6; border-top:1px solid #F0E1E1; font-size:12px; color:#786773;">
              <p style="margin:0 0 4px; font-weight:600; color:#30232A;">BandhSetu Monitoring System</p>
              <p style="margin:0; font-size:11px; color:#786773;">Automated notification &middot; Please do not reply to this email.</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""
        return subject, body_html, body_text, console_url

    @staticmethod
    def _send_smtp_alert_email(
        to_email: str,
        severity: str,
        title: str,
        sanitized_message: str,
        notification_type: str = "ALERT",
        smtp_cfg: Optional[Dict[str, Any]] = None,
        custom_html: Optional[str] = None,
        custom_text: Optional[str] = None,
        custom_subject: Optional[str] = None,
    ) -> Tuple[bool, Optional[str]]:
        cfg = smtp_cfg or {
            "host": settings.SMTP_HOST or "smtp.gmail.com",
            "port": int(settings.SMTP_PORT or 587),
            "user": settings.SMTP_USER,
            "password": settings.SMTP_PASSWORD,
            "from_email": settings.SMTP_FROM_EMAIL or settings.SMTP_USER,
            "from_name": settings.SMTP_FROM_NAME or "BandhSetu Alerts",
            "tls": True,
        }
        try:
            is_recovery = notification_type == "RECOVERY" or severity == "RECOVERED"
            subject_tag = "RECOVERED" if is_recovery else severity

            msg = MIMEMultipart("alternative")
            if custom_subject is not None:
                msg["Subject"] = custom_subject
            elif severity == "COMPANY_REG":
                msg["Subject"] = f"[BandhSetu] New Company Registration – {title}"
            else:
                clean_title = (title or "").strip()
                if clean_title.lower().startswith("[reopened]"):
                    clean_title = clean_title[len("[reopened]"):].strip()
                msg["Subject"] = f"[BandhSetu] {subject_tag}: {clean_title}"
            msg["From"] = f"{cfg['from_name']} <{cfg['from_email']}>"
            msg["To"] = to_email

            if custom_html is not None and custom_text is not None:
                body_text = custom_text
                body_html = custom_html
            else:
                gen_sub, body_html, body_text, _ = NotificationService.build_infrastructure_alert_email(
                    severity=subject_tag,
                    incident_status="RESOLVED" if is_recovery else "NEW",
                    title=title,
                    summary=sanitized_message,
                    service="BandhSetu Platform",
                    metric="Operational Health",
                    current_value="Operational" if is_recovery else "Alert Triggered",
                    threshold="Configured SLA",
                    environment=(settings.ENVIRONMENT or "Production").strip().title(),
                    detected_at_ist=format_ist_datetime(),
                    incident_ref="SYS-ALERT",
                    incident_id=None,
                    recommended_action="Open the Developer Console to inspect diagnostics and alert history.",
                )
                if custom_subject is None and severity != "COMPANY_REG":
                    msg.replace_header("Subject", gen_sub)
            msg.attach(MIMEText(body_text, "plain"))
            msg.attach(MIMEText(body_html, "html"))

            with smtplib.SMTP(cfg["host"], int(cfg["port"]), timeout=12) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(cfg["user"], cfg["password"])
                server.send_message(msg)
            return True, None
        except Exception as exc:
            logger.warning(f"Gmail SMTP delivery failed: {type(exc).__name__}")
            return False, _sanitize_smtp_error(f"{type(exc).__name__}: {str(exc)[:200]}")

    @classmethod
    def build_company_registration_email(
        cls,
        *,
        company_code: str,
        company_name: str,
        owner_name: str,
        owner_email: str,
        registered_at_ist: str,
        company_status: str,
    ) -> Tuple[str, str, str]:
        """
        Builds a responsive, maroon-branded HTML email + plaintext fallback + deep link URL
        for New Company Registration notifications. Never includes manager or artisan PII.
        """
        base_url = (settings.FRONTEND_URL or "http://localhost:5173").strip().rstrip("/")
        review_url = f"{base_url}/dev-console/companies/{company_code}"
        status_display = "Pending Review" if company_status == "PENDING_REVIEW" else company_status.replace("_", " ").title()
        badge_label = "PENDING APPROVAL" if company_status == "PENDING_REVIEW" else company_status.replace("_", " ").upper()

        esc_company_name = html.escape(company_name or "")
        esc_company_code = html.escape(company_code or "")
        esc_owner_name = html.escape(owner_name or "")
        esc_owner_email = html.escape(owner_email or "")
        esc_reg_date = html.escape(registered_at_ist or "")
        esc_status = html.escape(status_display)
        esc_badge = html.escape(badge_label)
        esc_url = html.escape(review_url, quote=True)

        body_text = (
            "BANDHSETU - PLATFORM NOTIFICATION\n"
            "New Company Registration\n"
            "Status: " + badge_label + "\n\n"
            "Hello Platform Developer,\n\n"
            "A new company has registered on BandhSetu. Please review the registration details "
            "and decide whether to approve or reject the application.\n\n"
            "Company Information:\n"
            f"- Company Name: {company_name}\n"
            f"- Company ID: {company_code}\n"
            f"- Company Owner: {owner_name}\n"
            f"- Owner Email: {owner_email}\n"
            f"- Registration Date (IST): {registered_at_ist}\n"
            f"- Status: {status_display}\n\n"
            "Required Action:\n"
            f"Review Company Registration: {review_url}\n"
            "Sign in to the BandhSetu Developer Console to approve or reject the company.\n\n"
            "BandhSetu Platform Team · Automated Notification"
        )

        body_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>New Company Registration — BandhSetu</title>
</head>
<body style="margin:0; padding:0; background-color:#FFF9F6; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; color:#30232A;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#FFF9F6; padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:600px; width:100%; background-color:#FFFFFF; border:1px solid #F0E1E1; border-radius:16px; overflow:hidden; box-shadow:0 4px 16px rgba(48,35,42,0.06);">
          <!-- Maroon Header -->
          <tr>
            <td style="background-color:#A50D3D; padding:24px 24px 20px; color:#FFFFFF;">
              <p style="margin:0 0 6px; font-size:11px; font-weight:700; letter-spacing:1.2px; text-transform:uppercase; color:#FCE7EE;">
                BANDHSETU &middot; PLATFORM NOTIFICATION
              </p>
              <h1 style="margin:0 0 6px; font-size:22px; line-height:1.25; font-weight:700; color:#FFFFFF;">
                New Company Registration
              </h1>
              <p style="margin:0; font-size:13px; color:#FCE7EE;">
                A new company is waiting for your review.
              </p>
            </td>
          </tr>

          <!-- Main Body -->
          <tr>
            <td style="padding:24px;">
              <!-- Status Indicator -->
              <table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin-bottom:18px;">
                <tr>
                  <td style="background-color:#FEF3C7; border:1px solid #F59E0B; border-radius:999px; padding:4px 12px; font-size:11px; font-weight:700; letter-spacing:0.6px; color:#92400E;">
                    {esc_badge}
                  </td>
                </tr>
              </table>

              <p style="margin:0 0 12px; font-size:15px; font-weight:700; color:#30232A;">
                Hello Platform Developer,
              </p>
              <p style="margin:0 0 20px; font-size:14px; line-height:1.6; color:#5A4A52;">
                A new company has registered on BandhSetu. Please review the registration details and decide whether to approve or reject the application.
              </p>

              <!-- Company Information Card -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#FFF9F6; border:1px solid #F0E1E1; border-radius:12px; margin-bottom:22px;">
                <tr>
                  <td colspan="2" style="padding:14px 16px 10px; border-bottom:1px solid #F0E1E1; font-size:13px; font-weight:700; color:#30232A;">
                    Company Information
                  </td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; width:42%; border-bottom:1px solid #F6EBEB;">Company Name</td>
                  <td style="padding:10px 16px; font-size:13px; font-weight:600; color:#30232A; border-bottom:1px solid #F6EBEB;">{esc_company_name}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; border-bottom:1px solid #F6EBEB;">Company ID</td>
                  <td style="padding:10px 16px; font-size:13px; font-weight:700; font-family:monospace; color:#A50D3D; border-bottom:1px solid #F6EBEB;">{esc_company_code}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; border-bottom:1px solid #F6EBEB;">Company Owner</td>
                  <td style="padding:10px 16px; font-size:13px; color:#30232A; border-bottom:1px solid #F6EBEB;">{esc_owner_name}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; border-bottom:1px solid #F6EBEB;">Owner Email</td>
                  <td style="padding:10px 16px; font-size:13px; color:#30232A; border-bottom:1px solid #F6EBEB; word-break:break-word;">{esc_owner_email}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773; border-bottom:1px solid #F6EBEB;">Registration Date</td>
                  <td style="padding:10px 16px; font-size:13px; color:#30232A; border-bottom:1px solid #F6EBEB;">{esc_reg_date}</td>
                </tr>
                <tr>
                  <td style="padding:10px 16px; font-size:12px; font-weight:600; color:#786773;">Status</td>
                  <td style="padding:10px 16px; font-size:13px; font-weight:700; color:#92400E;">{esc_status}</td>
                </tr>
              </table>

              <!-- Required Action CTA -->
              <p style="margin:0 0 6px; font-size:14px; font-weight:700; color:#30232A;">
                Required Action
              </p>
              <p style="margin:0 0 16px; font-size:13px; color:#5A4A52;">
                Review the company registration in the BandhSetu Developer Console.
              </p>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-bottom:12px;">
                <tr>
                  <td align="center" style="border-radius:10px; background-color:#A50D3D;">
                    <a href="{esc_url}" target="_blank" rel="noopener noreferrer" style="display:block; padding:13px 20px; font-size:14px; font-weight:700; color:#FFFFFF; text-decoration:none; border-radius:10px;">
                      Review Company Registration &rarr;
                    </a>
                  </td>
                </tr>
              </table>

              <p style="margin:0; text-align:center; font-size:12px; color:#786773;">
                This link opens the Developer Console. Sign in to approve or reject the company.
              </p>
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td style="padding:16px 24px; background-color:#FFF9F6; border-top:1px solid #F0E1E1; font-size:12px; color:#786773;">
              BandhSetu Platform Team &middot; Automated Notification
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""
        return body_html, body_text, review_url

    @classmethod
    def notify_company_registration(
        cls,
        *,
        company_id: int,
        company_code: str,
        company_name: str,
        owner_name: str,
        owner_email: str,
        registered_at_ist: str,
        company_status: str,
    ) -> None:
        """
        Notify Platform Developers (and optionally Platform Owner) asynchronously when a new company registers.
        Subject: [BandhSetu] New Company Registration – {Company Name}
        Never blocks or fails company registration if SMTP fails.
        """
        custom_html, custom_text, _review_url = cls.build_company_registration_email(
            company_code=company_code,
            company_name=company_name,
            owner_name=owner_name,
            owner_email=owner_email,
            registered_at_ist=registered_at_ist,
            company_status=company_status,
        )
        message = (
            f"Company Name: {company_name} | "
            f"Company ID: {company_code} (#{company_id}) | "
            f"Owner: {owner_name} ({owner_email}) | "
            f"Registered (IST): {registered_at_ist} | "
            f"Status: {company_status}"
        )
        cls.notify_event_async(
            notification_type="COMPANY_REGISTRATION",
            event_key=f"company_reg:{company_id}",
            severity="COMPANY_REG",
            title=company_name,
            sanitized_message=message,
            custom_html=custom_html,
            custom_text=custom_text,
        )

    @classmethod
    def notify_company_owner_status(
        cls,
        *,
        company_name: str,
        company_code: str,
        owner_email: Optional[str],
        status_label: str,
        reason: Optional[str] = None,
    ) -> None:
        """Optionally notify the company owner when approved, suspended, or rejected."""
        if not owner_email or "@" not in owner_email:
            return

        def _send():
            db = SessionLocal()
            try:
                cfg = cls.get_or_create_settings(db)
                smtp_cfg = cls.resolve_smtp_config(db)
                if not cfg.email_enabled or not smtp_cfg["configured"]:
                    return
                reason_txt = f" Reason: {reason}" if reason else ""
                cls._send_smtp_alert_email(
                    owner_email.strip().lower(),
                    "INFO" if status_label == "ACTIVE" else "WARNING",
                    f"Company Account {status_label}: {company_name} ({company_code})",
                    f"Your BandhSetu company '{company_name}' ({company_code}) status is now {status_label}.{reason_txt}",
                    notification_type="COMPANY_STATUS",
                    smtp_cfg=smtp_cfg,
                )
            except Exception as exc:
                logger.warning(f"Company owner status email notice: {type(exc).__name__}")
            finally:
                db.close()

        if os.environ.get("TESTING") == "1":
            _send()
        else:
            _async_executor.submit(_send)
