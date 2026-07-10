import time
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.auth.deps import get_bearer_token, verify_token
from app.auth.local_service import LocalAuthService, LocalAuthServiceError
from app.auth.oauth_service import OAuthError, build_authorize_url, handle_callback, logout_oauth_token, refresh_oauth_token
from app.auth.schemas import (
    CurrentUserResponse,
    EmailCodeDispatchResponse,
    EmailCodeResendRequest,
    EmailCodeVerifyRequest,
    EmailCodeVerifyResponse,
    LocalChangePasswordRequest,
    LocalChangePasswordResponse,
    LocalLoginRequest,
    LocalRegisterRequest,
    LocalRegisterResponse,
    LocalResetPasswordRequest,
    LocalResetPasswordResponse,
    LogoutResponse,
    OAuthAuthorizeResponse,
    RefreshTokenRequest,
    TokenResponse,
)
from app.core.config import (
    LOCAL_AUTH_OAUTH_LOGOUT_LIMIT_PER_WINDOW,
    LOCAL_AUTH_OAUTH_REFRESH_LIMIT_PER_WINDOW,
    LOCAL_AUTH_RATE_LIMIT_WINDOW_SECONDS,
    is_github_oauth_configured,
)
from app.core.request import get_client_ip

router = APIRouter()

_oauth_rate_limit_store: dict[str, list[float]] = {}


def _check_oauth_rate_limit(client_ip: str | None, action: str, max_attempts: int) -> None:
    key = f"oauth:{action}:{client_ip or 'unknown'}"
    now = time.time()
    timestamps = _oauth_rate_limit_store.setdefault(key, [])
    timestamps[:] = [value for value in timestamps if now - value < LOCAL_AUTH_RATE_LIMIT_WINDOW_SECONDS]
    if len(timestamps) >= max_attempts:
        raise OAuthError(429, "rate_limit_exceeded", "请求过于频繁，请稍后再试。")
    timestamps.append(now)


def _local_auth_service(request: Request) -> LocalAuthService:
    postgres_pool = getattr(request.app.state, "postgres_pool", None)
    if postgres_pool is None:
        raise LocalAuthServiceError(503, "local_auth_unavailable", "本地账号服务暂时不可用，请稍后再试。", True)
    return LocalAuthService(postgres_pool)


def _client_ip(request: Request) -> str:
    return get_client_ip(request)


def _error_response(exc: LocalAuthServiceError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": {
                "code": exc.code,
                "message": exc.message,
                "retryable": exc.retryable,
            }
        },
    )


@router.get("/api/auth/oauth/config")
async def oauth_config():
    providers: list[dict[str, Any]] = []
    if is_github_oauth_configured():
        providers.append({"provider": "github"})
    return {"providers": providers}


@router.post("/api/auth/oauth/{provider}/authorize", response_model=OAuthAuthorizeResponse)
async def oauth_authorize(provider: str, state: str = ""):
    import secrets as _secrets
    if not state:
        state = _secrets.token_urlsafe(16)
    try:
        url = await build_authorize_url(provider, state)
        return OAuthAuthorizeResponse(authorization_url=url, state=state)
    except OAuthError as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": {"code": exc.code, "message": exc.message}})


@router.get("/api/auth/oauth/{provider}/cb")
async def oauth_callback(provider: str, code: str = "", state: str = "", request: Request = None):
    if not code:
        return JSONResponse(status_code=400, content={"detail": {"code": "missing_code", "message": "缺少授权码"}})

    postgres_pool = getattr(request.app.state, "postgres_pool", None)
    if not postgres_pool:
        return JSONResponse(status_code=503, content={"detail": {"code": "db_unavailable", "message": "服务暂时不可用"}})

    try:
        result = await handle_callback(
            provider,
            code,
            postgres_pool,
            client_ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
    except OAuthError as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": {"code": exc.code, "message": exc.message}})

    query = urlencode(
        {
            "token": result["access_token"],
            "refresh_token": result["refresh_token"],
            "expires_at": result["expires_at"],
        }
    )
    redirect = RedirectResponse(url=f"globi://auth-callback?{query}", status_code=302)
    return redirect


@router.post("/api/auth/oauth/{provider}/refresh", response_model=TokenResponse)
async def oauth_refresh(provider: str, payload: RefreshTokenRequest, request: Request):
    _check_oauth_rate_limit(_client_ip(request), "refresh", LOCAL_AUTH_OAUTH_REFRESH_LIMIT_PER_WINDOW)
    postgres_pool = getattr(request.app.state, "postgres_pool", None)
    if not postgres_pool:
        return JSONResponse(status_code=503, content={"detail": {"code": "db_unavailable", "message": "服务暂时不可用"}})

    try:
        result = await refresh_oauth_token(
            provider,
            payload.refresh_token,
            postgres_pool,
            client_ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
        return TokenResponse(**result)
    except OAuthError as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": {"code": exc.code, "message": exc.message}})


@router.post("/api/auth/oauth/{provider}/logout", response_model=LogoutResponse)
async def oauth_logout(provider: str, payload: RefreshTokenRequest, request: Request):
    _check_oauth_rate_limit(_client_ip(request), "logout", LOCAL_AUTH_OAUTH_LOGOUT_LIMIT_PER_WINDOW)
    postgres_pool = getattr(request.app.state, "postgres_pool", None)
    if not postgres_pool:
        return JSONResponse(status_code=503, content={"detail": {"code": "db_unavailable", "message": "服务暂时不可用"}})

    try:
        result = await logout_oauth_token(provider, payload.refresh_token, postgres_pool)
        return LogoutResponse(**result)
    except OAuthError as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": {"code": exc.code, "message": exc.message}})


@router.get("/api/auth/me", response_model=CurrentUserResponse)
async def auth_me(
    request: Request,
    token: str = Depends(get_bearer_token),
    claims: dict[str, Any] = Depends(verify_token),
) -> CurrentUserResponse:
    postgres_pool = getattr(request.app.state, "postgres_pool", None)
    account = None
    if postgres_pool:
        from app.auth.storage import LocalAuthStore
        store = LocalAuthStore(postgres_pool)
        try:
            account = await store.get_local_account_by_family_sub(str(claims.get("sub") or "").strip())
        except Exception:
            pass

    if account:
        return CurrentUserResponse(
            sub=account["family_sub"],
            preferred_username=account["email"],
            name=claims.get("preferred_username"),
            email=account["email"],
            email_verified=account.get("email_verified_at") is not None,
            picture=claims.get("picture"),
            source=claims.get("source", "local"),
            claims=claims,
            userinfo={
                "sub": account["family_sub"],
                "email": account["email"],
                "email_verified": account.get("email_verified_at") is not None,
            },
        )

    return CurrentUserResponse(
        sub=claims.get("sub", ""),
        preferred_username=claims.get("preferred_username", ""),
        name=claims.get("name"),
        email=claims.get("email", ""),
        email_verified=True,
        picture=claims.get("picture"),
        source=claims.get("source", "oauth"),
        claims=claims,
        userinfo={"sub": claims["sub"], "email": claims.get("email", "")},
    )


@router.post("/api/auth/local/register", response_model=LocalRegisterResponse)
async def local_register(payload: LocalRegisterRequest, request: Request):
    try:
        service = _local_auth_service(request)
        return await service.register(email=payload.email, password=payload.password, client_ip=_client_ip(request))
    except LocalAuthServiceError as exc:
        return _error_response(exc)


@router.post("/api/auth/local/verify-email", response_model=EmailCodeVerifyResponse)
async def local_verify_email(payload: EmailCodeVerifyRequest, request: Request):
    try:
        service = _local_auth_service(request)
        return await service.verify_email(email=payload.email, code=payload.code, client_ip=_client_ip(request))
    except LocalAuthServiceError as exc:
        return _error_response(exc)


@router.post("/api/auth/local/resend-verification-code", response_model=EmailCodeDispatchResponse)
async def local_resend_verification_code(payload: EmailCodeResendRequest, request: Request):
    try:
        service = _local_auth_service(request)
        return await service.resend_verification_code(email=payload.email, client_ip=_client_ip(request))
    except LocalAuthServiceError as exc:
        return _error_response(exc)


@router.post("/api/auth/local/login", response_model=TokenResponse)
async def local_login(payload: LocalLoginRequest, request: Request):
    try:
        service = _local_auth_service(request)
        return await service.login(
            email=payload.email,
            password=payload.password,
            client_ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
    except LocalAuthServiceError as exc:
        return _error_response(exc)


@router.post("/api/auth/local/refresh", response_model=TokenResponse)
async def local_refresh(payload: RefreshTokenRequest, request: Request):
    try:
        service = _local_auth_service(request)
        return await service.refresh_local_token(
            refresh_token=payload.refresh_token,
            client_ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
    except LocalAuthServiceError as exc:
        return _error_response(exc)


@router.post("/api/auth/local/logout", response_model=LogoutResponse)
async def local_logout(payload: RefreshTokenRequest, request: Request):
    try:
        service = _local_auth_service(request)
        result = await service.logout_local_token(refresh_token=payload.refresh_token)
        return LogoutResponse(**result)
    except LocalAuthServiceError as exc:
        return _error_response(exc)


@router.post("/api/auth/local/forgot-password", response_model=EmailCodeDispatchResponse)
async def local_forgot_password(payload: EmailCodeResendRequest, request: Request):
    try:
        service = _local_auth_service(request)
        return await service.forgot_password(email=payload.email, client_ip=_client_ip(request))
    except LocalAuthServiceError as exc:
        return _error_response(exc)


@router.post("/api/auth/local/reset-password", response_model=LocalResetPasswordResponse)
async def local_reset_password(payload: LocalResetPasswordRequest, request: Request):
    try:
        service = _local_auth_service(request)
        return await service.reset_password(
            email=payload.email,
            code=payload.code,
            new_password=payload.new_password,
            client_ip=_client_ip(request),
        )
    except LocalAuthServiceError as exc:
        return _error_response(exc)


@router.post("/api/auth/local/change-password", response_model=LocalChangePasswordResponse)
async def local_change_password(
    payload: LocalChangePasswordRequest,
    request: Request,
    claims: dict[str, Any] = Depends(verify_token),
):
    if claims.get("source") != "local":
        raise HTTPException(status_code=403, detail="Only local accounts can change password here")

    try:
        service = _local_auth_service(request)
        return await service.change_password(
            family_sub=str(claims.get("sub") or "").strip(),
            old_password=payload.old_password,
            new_password=payload.new_password,
        )
    except LocalAuthServiceError as exc:
        return _error_response(exc)


@router.get("/api/private")
async def private_data(user: dict[str, Any] = Depends(verify_token)) -> dict[str, Any]:
    return {"message": "鉴权成功", "user_info": user}
