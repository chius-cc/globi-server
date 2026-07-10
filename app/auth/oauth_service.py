import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import httpx
from jose import jwt

from app.auth.storage import LocalAuthStore
from app.core.config import (
    GITHUB_CLIENT_ID,
    GITHUB_CLIENT_SECRET,
    LOCAL_AUTH_ACCESS_TOKEN_EXPIRES_MINUTES,
    LOCAL_AUTH_JWT_ALGORITHM,
    LOCAL_AUTH_JWT_ISSUER,
    LOCAL_AUTH_JWT_SECRET,
    LOCAL_AUTH_REFRESH_TOKEN_BYTES,
    LOCAL_AUTH_REFRESH_TOKEN_EXPIRES_DAYS,
    OAUTH_CALLBACK_BASE_URL,
    OAUTH_HTTP_TIMEOUT,
)

PROVIDER_CONFIGS: dict[str, dict[str, Any]] = {
    "github": {
        "client_id": lambda: GITHUB_CLIENT_ID,
        "client_secret": lambda: GITHUB_CLIENT_SECRET,
        "authorize_url": "https://github.com/login/oauth/authorize",
        "token_url": "https://github.com/login/oauth/access_token",
        "userinfo_url": "https://api.github.com/user",
        "scope": "user:email",
    },
}


class OAuthError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


async def build_authorize_url(provider: str, state: str) -> str:
    config = PROVIDER_CONFIGS.get(provider)
    if not config:
        raise OAuthError(400, "invalid_provider", f"不支持的登录方式: {provider}")

    client_id = config["client_id"]()
    if not client_id:
        raise OAuthError(503, "oauth_unconfigured", f"{provider} 登录尚未配置")

    params = {
        "client_id": client_id,
        "redirect_uri": f"{OAUTH_CALLBACK_BASE_URL}/api/auth/oauth/{provider}/cb",
        "scope": config["scope"],
        "state": state,
        "response_type": "code",
    }

    if provider == "qq":
        params["response_type"] = "code"

    query = "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items())
    return f"{config['authorize_url']}?{query}"


async def handle_callback(
    provider: str,
    code: str,
    postgres_pool: Any,
    *,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    config = PROVIDER_CONFIGS.get(provider)
    if not config:
        raise OAuthError(400, "invalid_provider", f"不支持的登录方式: {provider}")

    client_id = config["client_id"]()
    client_secret = config["client_secret"]()
    if not client_id or not client_secret:
        raise OAuthError(503, "oauth_unconfigured", f"{provider} 登录尚未配置")

    redirect_uri = f"{OAUTH_CALLBACK_BASE_URL}/api/auth/oauth/{provider}/cb"

    async with httpx.AsyncClient(timeout=OAUTH_HTTP_TIMEOUT) as client:
        access_token = await _exchange_code(client, provider, config, client_id, client_secret, code, redirect_uri)
        provider_user_id, email, name, avatar_url = await _fetch_userinfo(client, provider, config, access_token)

    store = LocalAuthStore(postgres_pool)

    existing = await store.get_oauth_account(provider, provider_user_id)
    if existing:
        family_sub = existing["family_sub"]
    else:
        family_sub = f"oauth_{provider}_{uuid4().hex}"
        now = datetime.now(UTC)
        placeholder_email = email or f"{provider}_{provider_user_id}@oauth.local"
        await store.create_local_account(
            family_sub=family_sub,
            email=placeholder_email,
            password_hash="",  # OAuth users don't need password
            now=now,
        )
        await store.verify_account_email(family_sub, now)
        await store.create_oauth_account(
            provider=provider,
            provider_user_id=provider_user_id,
            family_sub=family_sub,
            email=email,
            name=name,
            avatar_url=avatar_url,
            now=now,
        )

    return await _issue_oauth_token(
        family_sub=family_sub,
        email=email,
        name=name,
        provider=provider,
        store=store,
        client_ip=client_ip,
        user_agent=user_agent,
        update_login_at=True,
    )


async def refresh_oauth_token(
    provider: str,
    refresh_token: str,
    postgres_pool: Any,
    *,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    _assert_provider(provider)
    token_value = refresh_token.strip()
    if not token_value:
        raise OAuthError(401, "refresh_token_missing", "缺少刷新令牌。")

    now = datetime.now(UTC)
    store = LocalAuthStore(postgres_pool)
    token_row = await store.get_refresh_token_by_hash(_hash_text(token_value))
    if token_row is None or token_row.get("revoked_at") is not None:
        raise OAuthError(401, "refresh_token_invalid", "刷新令牌无效，请重新登录。")
    if token_row["expires_at"] <= now:
        raise OAuthError(401, "refresh_token_expired", "刷新令牌已过期，请重新登录。")

    oauth_account = await _get_oauth_account_by_family_sub(store, provider, token_row["family_sub"])
    if oauth_account is None:
        raise OAuthError(401, "refresh_token_invalid", "刷新令牌无效，请重新登录。")

    result = await _issue_oauth_token(
        family_sub=token_row["family_sub"],
        email=oauth_account.get("email"),
        name=oauth_account.get("name"),
        provider=provider,
        store=store,
        client_ip=client_ip,
        user_agent=user_agent,
        update_login_at=False,
    )
    await store.rotate_refresh_token(
        current_token_id=token_row["token_id"],
        rotated_at=now,
        replacement_token_id=result["refresh_token_id"],
    )
    result.pop("refresh_token_id", None)
    return result


async def logout_oauth_token(provider: str, refresh_token: str, postgres_pool: Any) -> dict[str, Any]:
    _assert_provider(provider)
    token_value = refresh_token.strip()
    if not token_value:
        return {"revoked": False, "end_session_url": None}

    store = LocalAuthStore(postgres_pool)
    token_row = await store.get_refresh_token_by_hash(_hash_text(token_value))
    if token_row is None:
        return {"revoked": False, "end_session_url": None}

    await store.revoke_refresh_token(token_row["token_id"], datetime.now(UTC))
    return {"revoked": True, "end_session_url": None}


async def _issue_oauth_token(
    *,
    family_sub: str,
    email: str | None,
    name: str | None,
    provider: str,
    store: LocalAuthStore,
    client_ip: str | None,
    user_agent: str | None,
    update_login_at: bool,
) -> dict[str, Any]:
    issued_at = datetime.now(UTC)
    access_expires_at = issued_at + timedelta(minutes=LOCAL_AUTH_ACCESS_TOKEN_EXPIRES_MINUTES)
    refresh_expires_at = issued_at + timedelta(days=LOCAL_AUTH_REFRESH_TOKEN_EXPIRES_DAYS)
    refresh_token = secrets.token_urlsafe(LOCAL_AUTH_REFRESH_TOKEN_BYTES)
    refresh_token_id = f"oauth_refresh_{uuid4().hex}"

    access_token = jwt.encode(
        {
            "sub": family_sub,
            "email": email or "",
            "preferred_username": name or email or "",
            "iss": LOCAL_AUTH_JWT_ISSUER,
            "iat": int(issued_at.timestamp()),
            "exp": int(access_expires_at.timestamp()),
            "token_use": "access",
            "source": provider,
        },
        LOCAL_AUTH_JWT_SECRET,
        algorithm=LOCAL_AUTH_JWT_ALGORITHM,
    )

    await store.create_refresh_token(
        token_id=refresh_token_id,
        family_sub=family_sub,
        token_hash=_hash_text(refresh_token),
        issued_at=issued_at,
        expires_at=refresh_expires_at,
        user_agent=user_agent,
        client_ip=client_ip,
    )
    if update_login_at:
        await store.update_last_login(family_sub, issued_at)

    return {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": int((access_expires_at - issued_at).total_seconds()),
        "expires_at": int(access_expires_at.timestamp()),
        "refresh_token": refresh_token,
        "refresh_token_id": refresh_token_id,
    }


async def _get_oauth_account_by_family_sub(
    store: LocalAuthStore,
    provider: str,
    family_sub: str,
) -> dict[str, Any] | None:
    accounts = await store.list_oauth_accounts(family_sub)
    return next((account for account in accounts if account.get("provider") == provider), None)


def _assert_provider(provider: str) -> None:
    if provider not in PROVIDER_CONFIGS:
        raise OAuthError(400, "invalid_provider", f"不支持的登录方式: {provider}")


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def _exchange_code(
    client: httpx.AsyncClient,
    provider: str,
    config: dict[str, Any],
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
) -> str:
    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }

    headers = {"Accept": "application/json"}
    if provider == "github":
        headers["Accept"] = "application/json"

    resp = await client.post(config["token_url"], data=payload, headers=headers)
    data = resp.json()

    if "error" in data:
        raise OAuthError(502, "oauth_token_failed", f"获取令牌失败: {data.get('error_description', data['error'])}")

    return str(data.get("access_token") or "")


async def _fetch_userinfo(
    client: httpx.AsyncClient,
    provider: str,
    config: dict[str, Any],
    access_token: str,
) -> tuple[str, str | None, str | None, str | None]:
    headers = {"Authorization": f"Bearer {access_token}"}

    if provider != "github":
        raise OAuthError(400, "invalid_provider", f"不支持的登录方式: {provider}")

    resp = await client.get(config["userinfo_url"], headers=headers)
    data = resp.json()

    uid = str(data.get("id", ""))
    email = data.get("email")
    if not email:
        email_resp = await client.get("https://api.github.com/user/emails", headers=headers)
        emails = email_resp.json()
        if isinstance(emails, list):
            primary = next((e for e in emails if e.get("primary")), None)
            email = (primary or emails[0] or {}).get("email") if emails else None
    return uid, email, data.get("login"), data.get("avatar_url")
