from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey
from app.database.session import Base
from app.models.user_session import UserSession


class PlatformSession(Base):
    """
    Tracks active authenticated sessions for platform-level users
    with automatic inactivity expiration and per-session revocation.
    """
    __tablename__ = "platform_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String(64), unique=True, index=True, nullable=False)
    platform_user_id = Column(Integer, ForeignKey("platform_users.id", ondelete="CASCADE"), nullable=False, index=True)

    ip_address = Column(String(60), nullable=True)
    user_agent = Column(String(255), nullable=True)
    device_label = Column(String(120), nullable=True)

    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_activity_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    revoke_reason = Column(String(100), nullable=True)

    @staticmethod
    def parse_device_label(user_agent: str) -> str:
        return UserSession.parse_device_label(user_agent)
