import hashlib
from datetime import datetime
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey
from app.database.session import Base


class UserInvitation(Base):
    """
    Stores expiring invitations sent by Primary Admin / Admin to onboard new users.
    """
    __tablename__ = "user_invitations"

    id = Column(Integer, primary_key=True, index=True)
    business_id = Column(Integer, default=1, nullable=False, index=True)
    invited_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    email = Column(String(255), index=True, nullable=True)
    phone = Column(String(30), index=True, nullable=True)
    full_name = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False, default="manager")  # "admin" or "manager"

    access_start_time = Column(String(10), default="09:00", nullable=False)
    access_end_time = Column(String(10), default="20:00", nullable=False)

    token_hash = Column(String(128), unique=True, index=True, nullable=False)
    status = Column(String(20), default="Pending", nullable=False, index=True)  # Pending, Accepted, Expired, Revoked
    expires_at = Column(DateTime, nullable=False)
    accepted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    @staticmethod
    def hash_token(raw_token: str) -> str:
        """Hashes an invitation token with SHA-256 before storing."""
        return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()

    def is_expired(self) -> bool:
        """Returns True if the invitation has passed its expiry timestamp."""
        return datetime.utcnow() > self.expires_at
