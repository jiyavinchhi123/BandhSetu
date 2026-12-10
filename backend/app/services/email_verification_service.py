import html
import logging
import os
import secrets
import smtplib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.email_verification import EmailVerificationToken
from app.models.platform_user import PlatformUser
from app.models.user import User
from app.services.access_control_service import access_control_service

logger = logging.getLogger("bandhsetu.services.email_verification")

_verify_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bandhsetu-verify-email")

VERIFICATION_TOKEN_TTL_HOURS = 24
RESEND_COOLDOWN_SECONDS = 60


class EmailVerificationService:
    """
    Production-grade email verification service for BandhSetu.
    Supports Company Owners, Company Managers ('company'),
    and Platform Owners, Platform Developers ('platform').
    """

    @staticmethod
    def build_verification_url(raw_token: str) -> str:
        base_url = (settings.FRONTEND_URL or "http://localhost:5173").strip().rstrip("/")
        return f"{base_url}/verify-email?token={raw_token}"

    @classmethod
    def build_verification_email(
        cls,
        *,
        recipient_name: str,
        recipient_email: str,
        raw_token: str,
        ttl_hours: int = VERIFICATION_TOKEN_TTL_HOURS,
    ) -> Tuple[str, str, str, str]:
        """
        Builds a responsive, maroon-branded HTML email + plaintext fallback
        with Subject: [BandhSetu] Verify Your Email Address.
        Never includes passwords or sensitive account credentials in the URL.
        """
        verify_url = cls.build_verification_url(raw_token)
        subject = "[BandhSetu] Verify Your Email Address"

        clean_name = (recipient_name or "User").strip()
        clean_email = (recipient_email or "").strip().lower()

        esc_name = html.escape(clean_name)
        esc_email = html.escape(clean_email)
        esc_url = html.escape(verify_url, quote=True)

        body_text = (
            "BANDHSETU - EMAIL VERIFICATION\n"
            "Verify Your Email Address\n\n"
            f"Hello {clean_name},\n\n"
            "Welcome to BandhSetu! To protect your account and confirm ownership of your registered "
            f"email address ({clean_email}), please verify your email before accessing BandhSetu.\n\n"
            "Verify Email Address:\n"
            f"{verify_url}\n\n"
            f"This verification link expires in {ttl_hours} hours and can only be used once.\n"
            "If you did not create or update a BandhSetu account, you can safely ignore this email.\n\n"
            "BandhSetu Platform Team · Automated Security Notification"
        )

        body_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Verify Your Email Address — BandhSetu</title>
</head>
<body style="margin:0; padding:0; background-color:#FFF9F6; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; color:#30232A;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#FFF9F6; padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:600px; width:100%; background-color:#FFFFFF; border:1px solid #F0E1E1; border-radius:16px; overflow:hidden; box-shadow:0 4px 16px rgba(48,35,42,0.06);">
          <!-- Maroon Header -->
          <tr>
            <td style="background-color:#A50D3D; padding:24px; color:#FFFFFF;">
              <p style="margin:0 0 6px; font-size:11px; font-weight:700; letter-spacing:1.2px; text-transform:uppercase; color:#FCE7EE;">
                BANDHSETU &middot; ACCOUNT SECURITY
              </p>
              <h1 style="margin:0 0 6px; font-size:22px; line-height:1.25; font-weight:700; color:#FFFFFF;">
                Verify Your Email Address
              </h1>
              <p style="margin:0; font-size:13px; color:#FCE7EE;">
                Confirm ownership of your email to activate your BandhSetu access.
              </p>
            </td>
          </tr>

          <!-- Body -->
          <tr>
            <td style="padding:24px;">
              <p style="margin:0 0 12px; font-size:15px; font-weight:700; color:#30232A;">
                Welcome to BandhSetu, {esc_name}!
              </p>
              <p style="margin:0 0 18px; font-size:14px; line-height:1.6; color:#5A4A52;">
                Please verify your registered email address before accessing BandhSetu. Email verification ensures that notifications, security alerts, and account recovery belong exclusively to you.
              </p>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#FFF9F6; border:1px solid #F0E1E1; border-radius:12px; margin-bottom:22px;">
                <tr>
                  <td style="padding:12px 16px; font-size:12px; font-weight:600; color:#786773; width:38%;">Registered Email</td>
                  <td align="right" style="padding:12px 16px; font-size:13px; font-weight:700; color:#30232A; word-break:break-word;">{esc_email}</td>
                </tr>
              </table>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-bottom:16px;">
                <tr>
                  <td align="center" style="border-radius:10px; background-color:#A50D3D;">
                    <a href="{esc_url}" target="_blank" rel="noopener noreferrer" style="display:block; padding:14px 20px; font-size:14px; font-weight:700; color:#FFFFFF; text-decoration:none; border-radius:10px;">
                      Verify Email Address &rarr;
                    </a>
                  </td>
                </tr>
              </table>

              <p style="margin:0 0 8px; font-size:12px; color:#786773; text-align:center;">
                If the button does not work, copy and paste this link into your browser:
              </p>
              <p style="margin:0 0 18px; font-size:11px; color:#A50D3D; text-align:center; word-break:break-all;">
                <a href="{esc_url}" style="color:#A50D3D; text-decoration:underline;">{esc_url}</a>
              </p>

              <div style="padding:12px 14px; border-radius:10px; background-color:#FEF3C7; border:1px solid #F59E0B; font-size:12px; color:#92400E;">
                <strong>Link Expiration:</strong> This verification link expires in <strong>{ttl_hours} hours</strong> and can only be used once.
              </div>
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td align="center" style="padding:16px 24px; background-color:#FFF9F6; border-top:1px solid #F0E1E1; font-size:12px; color:#786773;">
              <p style="margin:0 0 4px; font-weight:600; color:#30232A;">BandhSetu Platform Team</p>
              <p style="margin:0; font-size:11px; color:#786773;">Automated Security Notification &middot; If you did not request this, please ignore this email.</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""
        return subject, body_html, body_text, verify_url

    @staticmethod
    def _send_smtp_email(to_email: str, subject: str, html_body: str, text_body: str) -> bool:
        smtp_user = (settings.SMTP_USER or os.getenv("SMTP_USER") or "").strip()
        smtp_password = settings.SMTP_PASSWORD or os.getenv("SMTP_PASSWORD")
        smtp_host = settings.SMTP_HOST or os.getenv("SMTP_HOST", "smtp.gmail.com")
        smtp_port = int(settings.SMTP_PORT or os.getenv("SMTP_PORT", 587))
        from_email = (settings.SMTP_FROM_EMAIL or smtp_user or "no-reply@bandhsetu.internal").strip()
        from_name = settings.SMTP_FROM_NAME or "BandhSetu"

        if not smtp_user or not smtp_password:
            logger.info(f"[EmailVerification] SMTP unconfigured; verification email prepared for {to_email}")
            return False

        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = f"{from_name} <{from_email}>"
            msg["To"] = to_email
            msg.attach(MIMEText(text_body, "plain"))
            msg.attach(MIMEText(html_body, "html"))

            with smtplib.SMTP(smtp_host, smtp_port, timeout=12) as server:
                server.ehlo()
                if settings.SMTP_TLS:
                    server.starttls()
                    server.ehlo()
                server.login(smtp_user, smtp_password)
                server.send_message(msg)
            return True
        except Exception as exc:
            logger.warning(f"Verification email SMTP delivery failed: {type(exc).__name__}")
            return False

    @classmethod
    def check_resend_cooldown(
        cls,
        db: Session,
        *,
        user_type: str,
        user_id: int,
    ) -> Optional[int]:
        """Returns remaining cooldown seconds if a token was issued recently, else None."""
        latest = (
            db.query(EmailVerificationToken)
            .filter(
                EmailVerificationToken.user_type == user_type,
                EmailVerificationToken.user_id == user_id,
            )
            .order_by(EmailVerificationToken.created_at.desc())
            .first()
        )
        if not latest or not latest.created_at:
            return None
        elapsed = (datetime.utcnow() - latest.created_at).total_seconds()
        if elapsed < RESEND_COOLDOWN_SECONDS:
            return int(RESEND_COOLDOWN_SECONDS - elapsed)
        return None

    @classmethod
    def issue_and_send_verification(
        cls,
        db: Session,
        *,
        user_type: str,
        user_id: int,
        email: str,
        full_name: str,
        ttl_hours: int = VERIFICATION_TOKEN_TTL_HOURS,
    ) -> str:
        """
        Invalidates any prior unused verification tokens for this user,
        stores a new SHA-256 hashed single-use token, and dispatches the
        verification email via Gmail SMTP.
        """
        clean_email = email.strip().lower()
        now_utc = datetime.utcnow()

        # Invalidate all previously issued unused tokens for this account
        db.query(EmailVerificationToken).filter(
            EmailVerificationToken.user_type == user_type,
            EmailVerificationToken.user_id == user_id,
            EmailVerificationToken.is_used == False,
        ).update({
            EmailVerificationToken.is_used: True,
            EmailVerificationToken.used_at: now_utc,
        })

        raw_token = secrets.token_urlsafe(32)
        token_row = EmailVerificationToken(
            user_type=user_type,
            user_id=user_id,
            email=clean_email,
            token_hash=EmailVerificationToken.hash_token(raw_token),
            is_used=False,
            expires_at=now_utc + timedelta(hours=ttl_hours),
            created_at=now_utc,
        )
        db.add(token_row)
        db.commit()

        subject, html_body, text_body, _ = cls.build_verification_email(
            recipient_name=full_name,
            recipient_email=clean_email,
            raw_token=raw_token,
            ttl_hours=ttl_hours,
        )

        if os.environ.get("TESTING") == "1":
            cls._send_smtp_email(clean_email, subject, html_body, text_body)
        else:
            _verify_executor.submit(cls._send_smtp_email, clean_email, subject, html_body, text_body)

        return raw_token

    @classmethod
    def verify_token(
        cls,
        db: Session,
        *,
        raw_token: str,
        client_ip: str = "unknown",
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Validates a single-use verification token atomically.
        Binds token strictly to (user_type, user_id, email).
        Does NOT alter company approval or admin approval status.
        """
        clean_token = (raw_token or "").strip()
        if not clean_token or len(clean_token) < 16:
            return False, "Invalid or malformed verification link.", None

        token_hash = EmailVerificationToken.hash_token(clean_token)
        row = (
            db.query(EmailVerificationToken)
            .filter(EmailVerificationToken.token_hash == token_hash)
            .first()
        )
        if not row:
            return False, "Invalid verification link.", None
        if row.is_used:
            return False, "This verification link has already been used.", None
        if row.is_expired():
            row.is_used = True
            row.used_at = datetime.utcnow()
            db.commit()
            return False, "This verification link has expired. Please request a new one.", None

        if row.user_type == "platform":
            target = db.query(PlatformUser).filter(PlatformUser.id == row.user_id).first()
            biz_id = 0
        else:
            target = db.query(User).filter(User.id == row.user_id).first()
            biz_id = getattr(target, "business_id", 0) if target else 0

        if not target:
            return False, "Associated account no longer exists.", None

        # Bind token strictly to the current email address on the account
        if (target.email or "").strip().lower() != (row.email or "").strip().lower():
            row.is_used = True
            row.used_at = datetime.utcnow()
            db.commit()
            return False, "This verification link does not match your current email address.", None

        now_utc = datetime.utcnow()
        row.is_used = True
        row.used_at = now_utc
        target.is_email_verified = True
        # Note: For managers whose lock_reason was PENDING_VERIFICATION, transition cleanly to PENDING_APPROVAL
        # without bypassing admin approval (is_active stays False until admin approves).
        if row.user_type == "company" and getattr(target, "lock_reason", None) == "PENDING_VERIFICATION":
            target.lock_reason = "PENDING_APPROVAL"

        db.commit()

        access_control_service.log_audit(
            db=db,
            action="EMAIL_VERIFIED",
            user_id=target.id if row.user_type == "company" else None,
            user_email=target.email,
            user_role=target.role,
            ip_address=client_ip,
            details=f"Verified email ownership for {row.user_type} account {target.email}.",
            business_id=biz_id,
        )

        return True, "Your email address has been verified successfully.", {
            "user_type": row.user_type,
            "role": target.role,
        }
