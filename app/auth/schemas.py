from typing import Any

from pydantic import BaseModel, Field


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class LocalRegisterRequest(BaseModel):
    email: str
    password: str


class LocalRegisterResponse(BaseModel):
    email: str
    verification_required: bool
    code_ttl_seconds: int
    email_sent: bool


class EmailCodeVerifyRequest(BaseModel):
    email: str
    code: str = Field(min_length=6, max_length=6)


class EmailCodeResendRequest(BaseModel):
    email: str


class EmailCodeDispatchResponse(BaseModel):
    email: str
    code_ttl_seconds: int
    email_sent: bool | None = None
    accepted: bool | None = None


class EmailCodeVerifyResponse(BaseModel):
    email: str
    verified: bool


class LocalLoginRequest(BaseModel):
    email: str
    password: str


class LocalChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class LocalChangePasswordResponse(BaseModel):
    password_changed: bool


class LocalResetPasswordRequest(BaseModel):
    email: str
    code: str = Field(min_length=6, max_length=6)
    new_password: str


class LocalResetPasswordResponse(BaseModel):
    password_reset: bool


class TokenResponse(BaseModel):
    access_token: str
    token_type: str
    expires_in: int | None = None
    expires_at: int | None = None
    refresh_token: str | None = None
    id_token: str | None = None
    scope: str | None = None


class LogoutResponse(BaseModel):
    revoked: bool
    end_session_url: str | None = None


class CurrentUserResponse(BaseModel):
    sub: str | None = None
    preferred_username: str | None = None
    name: str | None = None
    email: str | None = None
    email_verified: bool | None = None
    picture: str | None = None
    source: str
    claims: dict[str, Any]
    userinfo: dict[str, Any] | None = None


class OAuthAuthorizeResponse(BaseModel):
    authorization_url: str
    state: str
