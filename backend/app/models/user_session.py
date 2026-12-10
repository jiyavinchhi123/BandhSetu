from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey
from app.database.session import Base


class UserSession(Base):
    """
    Tracks individual authenticated user sessions across devices/browsers.
    Supports automatic inactivity expiration and per-session viewing/revocation.
    """
    __tablename__ = "user_sessions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String(64), unique=True, index=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    business_id = Column(Integer, default=1, nullable=False, index=True)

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
        """Builds a human-readable device/browser summary from a User-Agent string."""
        ua = (user_agent or "").lower()
        browser = "Web Client"
        if "edg/" in ua or "edge/" in ua:
            browser = "Microsoft Edge"
        elif "chrome/" in ua and "safari/" in ua:
            browser = "Google Chrome"
        elif "firefox/" in ua:
            browser = "Mozilla Firefox"
        elif "safari/" in ua:
            browser = "Safari"
        elif "python" in ua or "httpx" in ua or "starlette" in ua or "test" in ua:
            browser = "API Client"

        os_name = "Unknown OS"
        if "windows" in ua:
            os_name = "Windows"
        elif "android" in ua:
            os_name = "Android"
        elif "iphone" in ua or "ipad" in ua:
            os_name = "iOS"
        elif "mac os" in ua or "macintosh" in ua:
            os_name = "macOS"
        elif "linux" in ua:
            os_name = "Linux"

        return f"{browser} on {os_name}"
