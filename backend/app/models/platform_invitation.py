import hashlib
from datetime import datetime
from sqlalchemy import Column, Integer, String, DateTime, Text, ForeignKey
from app.database.session import Base


class PlatformInvitation(Base):
    """
    Expiring, single-use invitation created exclusively by PLATFORM_OWNER
    to onboard additional PLATFORM_DEVELOPER or PLATFORM_OWNER accounts.
    """
    __tablename__ = "platform_invitations"

    id = Column(Integer, primary_key=True, index=True)
    invited_by_id = Column(Integer, ForeignKey("platform_users.id", ondelete="SET NULL"), nullable=True)

    email = Column(String(255), index=True, nullable=False)
    full_name = Column(String(255), nullable=False)
    role = Column(String(30), nullable=False, default="PLATFORM_DEVELOPER")
    permissions_json = Column(Text, nullable=False, default="[]")

    token_hash = Column(String(128), unique=True, index=True, nullable=False)
    status = Column(String(20), default="Pending", nullable=False, index=True)  # Pending, Accepted, Expired, Revoked
    expires_at = Column(DateTime, nullable=False)
    accepted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()

    def is_expired(self) -> bool:
        return datetime.utcnow() > self.expires_at
