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
from app.models.telemetry import PlatformNotification, PlatformNotificationSettings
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
    ) -> None:
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        cfg = cls.get_or_create_settings(db)
        eff_cooldown = cooldown_minutes if cooldown_minutes is not None else cfg.cooldown_minutes

        # 1. Record deduplicated dashboard notification
        if not cls._is_duplicate(db, dedup_key, "dashboard", eff_cooldown):
            db.add(
                PlatformNotification(
                    alert_id=alert_id,
                    incident_id=incident_id,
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
                    incident_id=incident_id,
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
    ) -> None:
        cls._dispatch_notification(
            db,
            alert_id=alert_id,
            notification_type="ALERT",
            dedup_key=f"alert:{alert_key}:{severity}",
            severity=severity,
            title=title,
            sanitized_message=sanitized_message,
            cooldown_minutes=cooldown_minutes,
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
    ) -> None:
        cfg = cls.get_or_create_settings(db)
        if not cfg.notify_on_recovery:
            return
        cls._dispatch_notification(
            db,
            alert_id=alert_id,
            notification_type="RECOVERY",
            dedup_key=f"recovery:{alert_key}",
            severity="RECOVERED",
            title=title,
            sanitized_message=sanitized_message,
            cooldown_minutes=5,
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
            ok, err = cls._send_smtp_alert_email(
                target_email,
                sev,
                row.title,
                row.message,
                notification_type=row.notification_type,
                smtp_cfg=smtp_cfg,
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
    def _send_smtp_alert_email(
        to_email: str,
        severity: str,
        title: str,
        sanitized_message: str,
        notification_type: str = "ALERT",
        smtp_cfg: Optional[Dict[str, Any]] = None,
        custom_html: Optional[str] = None,
        custom_text: Optional[str] = None,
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
            banner_color = "#15803D" if is_recovery else "#A20D38"
            ist_now = format_ist_datetime()

            msg = MIMEMultipart("alternative")
            if severity == "COMPANY_REG":
                msg["Subject"] = f"[BandhSetu] New Company Registration – {title}"
            else:
                msg["Subject"] = f"[BandhSetu {subject_tag}] {title}"
            msg["From"] = f"{cfg['from_name']} <{cfg['from_email']}>"
            msg["To"] = to_email

            body_text = custom_text if custom_text is not None else (
                f"BandhSetu Platform Alert ({subject_tag})\n"
                f"Incident: {title}\n"
                f"Timestamp (IST): {ist_now}\n"
                f"Details: {sanitized_message}\n\n"
                "Open /dev-console -> Alerts & Incidents for full diagnostics and history."
            )
            body_html = custom_html if custom_html is not None else f"""
            <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; max-width: 580px; margin: 0 auto; border: 1px solid #F0E1E1; border-radius: 14px; overflow: hidden; background: #FFFFFF;">
              <div style="background: {banner_color}; color: #FFFFFF; padding: 18px 22px;">
                <p style="margin: 0; font-size: 11px; letter-spacing: 1px; text-transform: uppercase; opacity: 0.9;">BandhSetu Infrastructure &amp; Operations</p>
                <h2 style="margin: 4px 0 0; font-size: 18px;">[BandhSetu {subject_tag}] {title}</h2>
              </div>
              <div style="padding: 20px 22px; color: #30232A; font-size: 14px; line-height: 1.55;">
                <p style="margin: 0 0 10px;"><strong>Timestamp (IST):</strong> {ist_now}</p>
                <div style="background: #FFF9F6; padding: 12px 14px; border-radius: 10px; border: 1px solid #F0E1E1; margin-bottom: 14px;">
                  {sanitized_message}
                </div>
                <p style="font-size: 12px; color: #786773; margin: 0;">
                  This automated notification was sent via Google Gmail SMTP (STARTTLS) to the registered Platform Owner.
                  Open <strong>/dev-console</strong> to review Alerts, Incidents, and Notification History.
                </p>
              </div>
            </div>
            """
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
