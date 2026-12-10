import json
from datetime import datetime
from typing import List
from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text, ForeignKey
from app.database.session import Base


PLATFORM_OWNER_ROLE = "PLATFORM_OWNER"
PLATFORM_DEVELOPER_ROLE = "PLATFORM_DEVELOPER"
VALID_PLATFORM_ROLES = (PLATFORM_OWNER_ROLE, PLATFORM_DEVELOPER_ROLE)

DEFAULT_DEVELOPER_PERMISSIONS = [
    "health:read",
    "logs:read",
    "backups:verify",
    "companies:metadata",
]

PLATFORM_PERMISSION_CATALOG = [
    {"key": "health:read", "name": "Read System Health & Performance", "description": "View backend health checks, DB latency, and API performance trends."},
    {"key": "logs:read", "name": "Read Error & Audit Logs", "description": "View redacted application errors and platform audit logs."},
    {"key": "backups:verify", "name": "Verify Backup Status", "description": "View automated backup health and verification status."},
    {"key": "companies:metadata", "name": "Read Company Metadata", "description": "View non-sensitive company directory and aggregated usage analytics."},
    {"key": "companies:approve", "name": "Approve / Reject Pending Companies", "description": "Approve or reject PENDING_REVIEW company registrations without accessing company operational data."},
    {"key": "alerts:read", "name": "Read Alerts & Incidents", "description": "View active alerts, alert history, incidents, and notifications."},
    {"key": "alerts:acknowledge", "name": "Acknowledge Alerts & Manage Incidents", "description": "Acknowledge active alerts, open incidents, and add investigation notes."},
    {"key": "alerts:resolve", "name": "Resolve Alerts & Incidents", "description": "Mark operational alerts and incidents as Resolved."},
    {"key": "alerts:configure", "name": "Configure Alert Rules", "description": "Owner-level permission to tune operational alert thresholds."},
    {"key": "companies:suspend", "name": "Suspend Companies", "description": "Suspend tenant companies while preserving all data."},
    {"key": "companies:reactivate", "name": "Reactivate Companies", "description": "Restore access for suspended tenant companies."},
    {"key": "platform_users:read", "name": "Read Platform Users & Sessions", "description": "View internal platform accounts and active sessions."},
    {"key": "platform_users:manage", "name": "Manage Platform Developers", "description": "Invite, suspend, or reactivate platform developer accounts."},
    {"key": "platform_permissions:manage", "name": "Manage Developer Permissions", "description": "Grant or revoke explicit developer permissions."},
    {"key": "platform_sessions:revoke", "name": "Revoke Platform Sessions", "description": "Terminate active platform user sessions."},
    {"key": "audit:read", "name": "Search & Filter Audit Logs", "description": "Search and filter immutable platform audit records."},
]

VALID_DEVELOPER_PERMISSION_KEYS = {item["key"] for item in PLATFORM_PERMISSION_CATALOG}


def validate_developer_permissions(permissions: List[str]) -> List[str]:
    """Validate and normalize explicit developer permissions; never allows '*' or unknown keys."""
    cleaned = sorted(set(str(p).strip() for p in (permissions or []) if str(p).strip()))
    invalid = [p for p in cleaned if p not in VALID_DEVELOPER_PERMISSION_KEYS]
    if invalid:
        raise ValueError(f"Unsupported or disallowed developer permissions: {', '.join(invalid)}")
    return cleaned


class PlatformUser(Base):
    """
    Isolated internal platform-level identity table (PLATFORM_OWNER, PLATFORM_DEVELOPER).
    Completely separate from tenant `users` so platform roles never collide with
    Company Admin or Company Manager permissions.
    """
    __tablename__ = "platform_users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    full_name = Column(String(255), nullable=False)
    hashed_password = Column(String(255), nullable=False)

    role = Column(String(30), nullable=False, default=PLATFORM_DEVELOPER_ROLE)
    # JSON-encoded list of explicit permissions for PLATFORM_DEVELOPER
    permissions_json = Column(Text, nullable=False, default="[]")

    is_active = Column(Boolean, default=True, nullable=False)
    is_locked = Column(Boolean, default=False, nullable=False)
    is_email_verified = Column(Boolean, default=False, nullable=False)
    lock_reason = Column(String(255), nullable=True)

    failed_login_attempts = Column(Integer, default=0, nullable=False)
    login_locked_until = Column(DateTime, nullable=True)

    token_version = Column(Integer, default=1, nullable=False)
    created_by_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)

    last_login_at = Column(DateTime, nullable=True)
    last_login_ip = Column(String(60), nullable=True)
    last_login_user_agent = Column(String(255), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    def get_permissions(self) -> List[str]:
        if self.role == PLATFORM_OWNER_ROLE:
            return ["*"]
        try:
            perms = json.loads(self.permissions_json or "[]")
            return [str(p) for p in perms] if isinstance(perms, list) else []
        except Exception:
            return []

    def set_permissions(self, permissions: List[str]) -> None:
        self.permissions_json = json.dumps(sorted(set(str(p).strip() for p in permissions if str(p).strip())))

    def has_permission(self, permission: str) -> bool:
        if self.role == PLATFORM_OWNER_ROLE:
            return True
        return permission in self.get_permissions()

    def is_owner(self) -> bool:
        return self.role == PLATFORM_OWNER_ROLE
