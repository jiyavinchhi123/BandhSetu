from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field, ConfigDict


class PlatformLoginRequest(BaseModel):
    email: str = Field(..., min_length=5)
    password: str = Field(..., min_length=6)


class PlatformMfaChallengeResponse(BaseModel):
    mfa_required: bool = True
    challenge_token: str
    masked_recipient: str
    expires_in_seconds: int = 300
    message: str
    dev_mfa_code: Optional[str] = None


class PlatformMfaVerifyRequest(BaseModel):
    challenge_token: str = Field(..., min_length=16)
    code: str = Field(..., min_length=4, max_length=10)


class PlatformUserResponse(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    permissions: List[str] = []
    is_active: bool
    is_locked: bool
    lock_reason: Optional[str] = None
    last_login_at: Optional[datetime] = None
    last_login_ip: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PlatformTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    scope: str = "platform"
    user: PlatformUserResponse


class PlatformSessionResponse(BaseModel):
    session_id: str
    ip_address: Optional[str] = None
    device_label: Optional[str] = None
    is_active: bool
    is_current: bool = False
    created_at: datetime
    last_activity_at: datetime
    expires_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PlatformInvitationCreateRequest(BaseModel):
    email: str = Field(..., min_length=5)
    full_name: str = Field(..., min_length=2)
    role: str = Field(default="PLATFORM_DEVELOPER")
    permissions: List[str] = Field(default_factory=list)
    expires_in_hours: int = Field(default=24, ge=1, le=72)


class PlatformInvitationResponse(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    permissions: List[str] = []
    status: str
    expires_at: datetime
    accepted_at: Optional[datetime] = None
    created_at: datetime
    dev_invite_token: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class PlatformInvitationAcceptRequest(BaseModel):
    token: str = Field(..., min_length=16)
    password: str = Field(..., min_length=10)


class PlatformUserUpdateRequest(BaseModel):
    role: Optional[str] = None
    permissions: Optional[List[str]] = None
    is_active: Optional[bool] = None
    is_locked: Optional[bool] = None
    lock_reason: Optional[str] = None
    confirm_password: Optional[str] = None


class CompanyStatusActionRequest(BaseModel):
    reason: str = Field(..., min_length=5, max_length=500)
    confirm_password: str = Field(..., min_length=6)


class CompanyApproveRequest(BaseModel):
    confirm_password: str = Field(..., min_length=6)
    reason: Optional[str] = Field(None, max_length=500)
