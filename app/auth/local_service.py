import hashlib
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, status
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, VerifyMismatchError
from asyncpg.exceptions import UniqueViolationError
from jose import JWTError, jwt

from app.auth.email_service import EmailDeliveryError, EmailService
from app.auth.schemas import CurrentUserResponse, TokenResponse
from app.auth.storage import LocalAuthStore
from app.core.config import (
    LOCAL_AUTH_ACCESS_TOKEN_EXPIRES_MINUTES,
    LOCAL_AUTH_EMAIL_CODE_LENGTH,
    LOCAL_AUTH_EMAIL_CODE_MAX_ATTEMPTS,
    LOCAL_AUTH_EMAIL_CODE_TTL_SECONDS,
    LOCAL_AUTH_EMAIL_SEND_COOLDOWN_SECONDS,
    LOCAL_AUTH_FORGOT_PASSWORD_LIMIT_PER_WINDOW,
    LOCAL_AUTH_JWT_ALGORITHM,
    LOCAL_AUTH_JWT_ISSUER,
    LOCAL_AUTH_JWT_SECRET,
    LOCAL_AUTH_LOGIN_LIMIT_PER_WINDOW,
    LOCAL_AUTH_PASSWORD_MIN_LENGTH,
    LOCAL_AUTH_RATE_LIMIT_WINDOW_SECONDS,
    LOCAL_AUTH_REFRESH_TOKEN_BYTES,
    LOCAL_AUTH_REFRESH_TOKEN_EXPIRES_DAYS,
    LOCAL_AUTH_REGISTER_LIMIT_PER_WINDOW,
    LOCAL_AUTH_RESEND_LIMIT_PER_WINDOW,
    LOCAL_AUTH_RESET_CODE_TTL_SECONDS,
    LOCAL_AUTH_RESET_PASSWORD_LIMIT_PER_WINDOW,
    LOCAL_AUTH_VERIFY_LIMIT_PER_WINDOW,
    LOCAL_AUTH_OAUTH_REFRESH_LIMIT_PER_WINDOW,
    LOCAL_AUTH_OAUTH_LOGOUT_LIMIT_PER_WINDOW,
    is_local_auth_configured,
)


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_rate_limit_store: dict[str, list[float]] = {}
_password_hasher = PasswordHasher()


class LocalAuthServiceError(Exception):
    def __init__(self, status_code: int, code: str, message: str, retryable: bool):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable


def _pbkdf2_hash(password: str, salt: bytes | None = None) -> str:
    if salt is not None:
        raise ValueError("Argon2id hashing does not accept external salt")
    return _password_hasher.hash(password)


def _verify_pbkdf2_hash(password: str, encoded_hash: str) -> bool:
    try:
        return bool(_password_hasher.verify(encoded_hash, password))
    except VerifyMismatchError:
        return False
    except (Argon2Error, ValueError, TypeError):
        return False


def is_local_access_token(token: str) -> bool:
    if token.count(".") != 2:
        return False

    try:
        claims = jwt.get_unverified_claims(token)
    except JWTError:
        return False

    return claims.get("iss") == LOCAL_AUTH_JWT_ISSUER and claims.get("token_use") == "access"


class LocalAuthService:
    def __init__(self, postgres_pool: Any):
        if not is_local_auth_configured():
            raise LocalAuthServiceError(503, "local_auth_unavailable", "本地账号登录暂时不可用，请稍后再试。", True)
        self._store = LocalAuthStore(postgres_pool)
        self._email_service = EmailService()

    async def register(
        self,
        *,
        email: str,
        password: str,
        client_ip: str | None,
    ) -> dict[str, Any]:
        self._check_rate_limit(client_ip, "register", LOCAL_AUTH_REGISTER_LIMIT_PER_WINDOW)
        normalized_email = self._normalize_email(email)
        self._validate_password(password)

        try:
            existing = await self._store.get_local_account_by_email(normalized_email)
        except Exception as exc:
            raise self._service_unavailable("本地账号服务暂时不可用，请稍后再试。") from exc

        if existing is not None:
            if existing.get("email_verified_at") is not None:
                raise LocalAuthServiceError(409, "email_already_registered", "该邮箱已注册，请直接登录。", False)

            raise LocalAuthServiceError(409, "email_verification_pending", "该邮箱已注册但尚未完成验证，请先验证邮箱。", False)

        now = datetime.now(UTC)
        family_sub = self._generate_family_sub()
        password_hash = _pbkdf2_hash(password)
        code = self._generate_email_code()

        try:
            await self._store.create_local_account(
                family_sub=family_sub,
                email=normalized_email,
                password_hash=password_hash,
                now=now,
            )
            await self._store.create_email_challenge(
                challenge_id=self._generate_id("email_challenge"),
                email=normalized_email,
                family_sub=family_sub,
                scene="verify_email",
                code_hash=self._hash_text(code),
                created_at=now,
                expires_at=now + timedelta(seconds=LOCAL_AUTH_EMAIL_CODE_TTL_SECONDS),
            )
            await self._email_service.send_local_auth_code(to_email=normalized_email, code=code, scene="verify_email")
        except EmailDeliveryError as exc:
            raise LocalAuthServiceError(503, "email_delivery_failed", "验证码发送失败，请稍后再试。", True) from exc
        except Exception as exc:
            if self._is_unique_violation(exc):
                raise LocalAuthServiceError(409, "email_already_registered", "该邮箱已注册，请直接登录。", False) from exc
            raise self._service_unavailable("本地账号注册失败，请稍后再试。") from exc

        return {
            "email": normalized_email,
            "verification_required": True,
            "code_ttl_seconds": LOCAL_AUTH_EMAIL_CODE_TTL_SECONDS,
            "email_sent": True,
        }

    async def verify_email(self, *, email: str, code: str, client_ip: str | None) -> dict[str, Any]:
        self._check_rate_limit(client_ip, "verify", LOCAL_AUTH_VERIFY_LIMIT_PER_WINDOW)
        normalized_email = self._normalize_email(email)
        account, challenge = await self._load_account_and_challenge(normalized_email, "verify_email")

        if account.get("email_verified_at") is not None:
            return {"email": normalized_email, "verified": True}

        await self._assert_email_code(challenge, code)
        verified_at = datetime.now(UTC)

        try:
            await self._store.verify_account_email(account["family_sub"], verified_at)
            await self._store.consume_email_challenge(challenge["challenge_id"], verified_at)
        except Exception as exc:
            raise self._service_unavailable("邮箱验证失败，请稍后再试。") from exc

        return {"email": normalized_email, "verified": True}

    async def resend_verification_code(self, *, email: str, client_ip: str | None) -> dict[str, Any]:
        self._check_rate_limit(client_ip, "resend", LOCAL_AUTH_RESEND_LIMIT_PER_WINDOW)
        normalized_email = self._normalize_email(email)

        try:
            account = await self._store.get_local_account_by_email(normalized_email)
        except Exception as exc:
            raise self._service_unavailable("本地账号服务暂时不可用，请稍后再试。") from exc

        if account is None:
            raise LocalAuthServiceError(404, "email_not_registered", "该邮箱尚未注册。", False)
        if account.get("email_verified_at") is not None:
            raise LocalAuthServiceError(409, "email_already_verified", "该邮箱已完成验证，请直接登录。", False)

        code = self._generate_email_code()
        now = datetime.now(UTC)

        try:
            latest = await self._store.get_latest_email_challenge(normalized_email, "verify_email")
            if latest and (now - latest["last_sent_at"]).total_seconds() < LOCAL_AUTH_EMAIL_SEND_COOLDOWN_SECONDS:
                raise LocalAuthServiceError(
                    429,
                    "email_code_cooldown",
                    "验证码发送过于频繁，请稍后再试。",
                    True,
                )

            await self._store.create_email_challenge(
                challenge_id=self._generate_id("email_challenge"),
                email=normalized_email,
                family_sub=account["family_sub"],
                scene="verify_email",
                code_hash=self._hash_text(code),
                created_at=now,
                expires_at=now + timedelta(seconds=LOCAL_AUTH_EMAIL_CODE_TTL_SECONDS),
            )
            await self._email_service.send_local_auth_code(to_email=normalized_email, code=code, scene="verify_email")
        except LocalAuthServiceError:
            raise
        except EmailDeliveryError as exc:
            raise LocalAuthServiceError(503, "email_delivery_failed", "验证码发送失败，请稍后再试。", True) from exc
        except Exception as exc:
            raise self._service_unavailable("验证码发送失败，请稍后再试。") from exc

        return {
            "email": normalized_email,
            "code_ttl_seconds": LOCAL_AUTH_EMAIL_CODE_TTL_SECONDS,
            "email_sent": True,
        }

    async def login(
        self,
        *,
        email: str,
        password: str,
        client_ip: str | None,
        user_agent: str | None,
    ) -> TokenResponse:
        self._check_rate_limit(client_ip, "login", LOCAL_AUTH_LOGIN_LIMIT_PER_WINDOW)
        normalized_email = self._normalize_email(email)

        try:
            account = await self._store.get_local_account_by_email(normalized_email)
            await self._store.delete_expired_refresh_tokens()
        except Exception as exc:
            raise self._service_unavailable("本地账号服务暂时不可用，请稍后再试。") from exc

        if account is None or not _verify_pbkdf2_hash(password, account["password_hash"]):
            raise LocalAuthServiceError(401, "invalid_credentials", "邮箱或密码错误。", False)

        if account.get("email_verified_at") is None:
            raise LocalAuthServiceError(403, "email_not_verified", "请先完成邮箱验证后再登录。", False)

        response, _refresh_token_id = await self._issue_token_pair(
            account=account,
            client_ip=client_ip,
            user_agent=user_agent,
            update_login_at=True,
        )
        return response

    async def refresh_local_token(
        self,
        *,
        refresh_token: str,
        client_ip: str | None,
        user_agent: str | None,
    ) -> TokenResponse:
        token_value = refresh_token.strip()
        if not token_value:
            raise LocalAuthServiceError(401, "refresh_token_missing", "缺少刷新令牌。", False)

        now = datetime.now(UTC)
        try:
            token_row = await self._store.get_refresh_token_by_hash(self._hash_text(token_value))
        except Exception as exc:
            raise self._service_unavailable("本地账号服务暂时不可用，请稍后再试。") from exc

        if token_row is None or token_row.get("revoked_at") is not None:
            raise LocalAuthServiceError(401, "refresh_token_invalid", "刷新令牌无效，请重新登录。", False)
        if token_row["expires_at"] <= now:
            raise LocalAuthServiceError(401, "refresh_token_expired", "刷新令牌已过期，请重新登录。", False)

        try:
            account = await self._store.get_local_account_by_family_sub(token_row["family_sub"])
        except Exception as exc:
            raise self._service_unavailable("本地账号服务暂时不可用，请稍后再试。") from exc

        if account is None:
            raise LocalAuthServiceError(401, "invalid_token", "登录态无效，请重新登录。", False)

        response, replacement_token_id = await self._issue_token_pair(
            account=account,
            client_ip=client_ip,
            user_agent=user_agent,
            update_login_at=False,
        )

        try:
            await self._store.rotate_refresh_token(
                current_token_id=token_row["token_id"],
                rotated_at=now,
                replacement_token_id=replacement_token_id,
            )
        except Exception as exc:
            raise self._service_unavailable("刷新登录态失败，请稍后再试。") from exc

        return response

    async def logout_local_token(self, *, refresh_token: str) -> dict[str, Any]:
        token_value = refresh_token.strip()
        if not token_value:
            return {"revoked": False, "end_session_url": None}

        try:
            token_row = await self._store.get_refresh_token_by_hash(self._hash_text(token_value))
            if token_row is None:
                return {"revoked": False, "end_session_url": None}
            await self._store.revoke_refresh_token(token_row["token_id"], datetime.now(UTC))
        except Exception as exc:
            raise self._service_unavailable("退出登录失败，请稍后再试。") from exc

        return {"revoked": True, "end_session_url": None}

    async def forgot_password(self, *, email: str, client_ip: str | None) -> dict[str, Any]:
        self._check_rate_limit(client_ip, "forgot_password", LOCAL_AUTH_FORGOT_PASSWORD_LIMIT_PER_WINDOW)
        normalized_email = self._normalize_email(email)

        try:
            account = await self._store.get_local_account_by_email(normalized_email)
        except Exception as exc:
            raise self._service_unavailable("本地账号服务暂时不可用，请稍后再试。") from exc

        if account is None or account.get("email_verified_at") is None:
            return {
                "email": normalized_email,
                "accepted": True,
                "code_ttl_seconds": LOCAL_AUTH_RESET_CODE_TTL_SECONDS,
            }

        code = self._generate_email_code()
        now = datetime.now(UTC)

        try:
            latest = await self._store.get_latest_email_challenge(normalized_email, "reset_password")
            if latest and (now - latest["last_sent_at"]).total_seconds() < LOCAL_AUTH_EMAIL_SEND_COOLDOWN_SECONDS:
                return {
                    "email": normalized_email,
                    "accepted": True,
                    "code_ttl_seconds": LOCAL_AUTH_RESET_CODE_TTL_SECONDS,
                }

            await self._store.create_email_challenge(
                challenge_id=self._generate_id("email_challenge"),
                email=normalized_email,
                family_sub=account["family_sub"],
                scene="reset_password",
                code_hash=self._hash_text(code),
                created_at=now,
                expires_at=now + timedelta(seconds=LOCAL_AUTH_RESET_CODE_TTL_SECONDS),
            )
            await self._email_service.send_local_auth_code(to_email=normalized_email, code=code, scene="reset_password")
        except EmailDeliveryError as exc:
            raise LocalAuthServiceError(503, "email_delivery_failed", "验证码发送失败，请稍后再试。", True) from exc
        except Exception as exc:
            raise self._service_unavailable("验证码发送失败，请稍后再试。") from exc

        return {
            "email": normalized_email,
            "accepted": True,
            "code_ttl_seconds": LOCAL_AUTH_RESET_CODE_TTL_SECONDS,
        }

    async def reset_password(self, *, email: str, code: str, new_password: str, client_ip: str | None) -> dict[str, Any]:
        self._check_rate_limit(client_ip, "reset_password", LOCAL_AUTH_RESET_PASSWORD_LIMIT_PER_WINDOW)
        normalized_email = self._normalize_email(email)
        self._validate_password(new_password)
        account, challenge = await self._load_account_and_challenge(normalized_email, "reset_password")
        await self._assert_email_code(challenge, code)
        changed_at = datetime.now(UTC)

        try:
            await self._store.update_password(account["family_sub"], _pbkdf2_hash(new_password), changed_at)
            await self._store.consume_email_challenge(challenge["challenge_id"], changed_at)
            await self._store.revoke_all_refresh_tokens_for_family_sub(account["family_sub"], changed_at)
        except Exception as exc:
            raise self._service_unavailable("重置密码失败，请稍后再试。") from exc

        return {"password_reset": True}

    async def change_password(self, *, family_sub: str, old_password: str, new_password: str) -> dict[str, Any]:
        self._validate_password(new_password)

        try:
            account = await self._store.get_local_account_by_family_sub(family_sub)
        except Exception as exc:
            raise self._service_unavailable("本地账号服务暂时不可用，请稍后再试。") from exc

        if account is None:
            raise LocalAuthServiceError(404, "local_account_not_found", "本地账号不存在。", False)
        if not _verify_pbkdf2_hash(old_password, account["password_hash"]):
            raise LocalAuthServiceError(401, "invalid_old_password", "旧密码不正确。", False)

        changed_at = datetime.now(UTC)
        try:
            await self._store.update_password(account["family_sub"], _pbkdf2_hash(new_password), changed_at)
            await self._store.revoke_all_refresh_tokens_for_family_sub(account["family_sub"], changed_at)
        except Exception as exc:
            raise self._service_unavailable("修改密码失败，请稍后再试。") from exc

        return {"password_changed": True}

    async def verify_local_access_token(self, token: str) -> dict[str, Any]:
        secret = LOCAL_AUTH_JWT_SECRET
        if not secret:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token issuer")

        try:
            claims = jwt.decode(
                token,
                secret,
                algorithms=[LOCAL_AUTH_JWT_ALGORITHM],
                issuer=LOCAL_AUTH_JWT_ISSUER,
            )
        except JWTError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Token invalid or expired: {exc}",
            ) from exc

        if claims.get("token_use") != "access":
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")

        return claims

    async def local_user_from_claims(self, claims: dict[str, Any]) -> CurrentUserResponse:
        try:
            account = await self._store.get_local_account_by_family_sub(str(claims.get("sub") or "").strip())
        except Exception as exc:
            raise self._service_unavailable("本地账号服务暂时不可用，请稍后再试。") from exc

        if account is None:
            raise LocalAuthServiceError(404, "local_account_not_found", "本地账号不存在。", False)

        return CurrentUserResponse(
            sub=account["family_sub"],
            preferred_username=account["email"],
            name=None,
            email=account["email"],
            email_verified=account.get("email_verified_at") is not None,
            picture=None,
            source="local",
            claims=claims,
            userinfo={
                "sub": account["family_sub"],
                "email": account["email"],
                "email_verified": account.get("email_verified_at") is not None,
            },
        )

    async def _issue_token_pair(
        self,
        *,
        account: dict[str, Any],
        client_ip: str | None,
        user_agent: str | None,
        update_login_at: bool,
    ) -> tuple[TokenResponse, str]:
        issued_at = datetime.now(UTC)
        access_expires_at = issued_at + timedelta(minutes=LOCAL_AUTH_ACCESS_TOKEN_EXPIRES_MINUTES)
        refresh_expires_at = issued_at + timedelta(days=LOCAL_AUTH_REFRESH_TOKEN_EXPIRES_DAYS)
        refresh_token = secrets.token_urlsafe(LOCAL_AUTH_REFRESH_TOKEN_BYTES)
        refresh_token_id = self._generate_id("refresh")
        secret = LOCAL_AUTH_JWT_SECRET
        if not secret:
            raise self._service_unavailable("本地账号登录暂时不可用，请稍后再试。")

        access_token = jwt.encode(
            {
                "sub": account["family_sub"],
                "email": account["email"],
                "preferred_username": account["email"],
                "iss": LOCAL_AUTH_JWT_ISSUER,
                "iat": int(issued_at.timestamp()),
                "exp": int(access_expires_at.timestamp()),
                "token_use": "access",
                "source": "local",
            },
            secret,
            algorithm=LOCAL_AUTH_JWT_ALGORITHM,
        )

        try:
            await self._store.create_refresh_token(
                token_id=refresh_token_id,
                family_sub=account["family_sub"],
                token_hash=self._hash_text(refresh_token),
                issued_at=issued_at,
                expires_at=refresh_expires_at,
                user_agent=user_agent,
                client_ip=client_ip,
            )
            if update_login_at:
                await self._store.update_last_login(account["family_sub"], issued_at)
        except Exception as exc:
            raise self._service_unavailable("签发登录态失败，请稍后再试。") from exc

        return (
            TokenResponse(
                access_token=access_token,
                token_type="Bearer",
                expires_in=int((access_expires_at - issued_at).total_seconds()),
                expires_at=int(access_expires_at.timestamp()),
                refresh_token=refresh_token,
                id_token=None,
                scope="local_auth",
            ),
            refresh_token_id,
        )

    async def _assert_email_code(self, challenge: dict[str, Any], code: str) -> None:
        now = datetime.now(UTC)
        if challenge.get("consumed_at") is not None:
            raise LocalAuthServiceError(409, "email_code_used", "验证码已使用，请重新获取。", False)
        if challenge["expires_at"] <= now:
            raise LocalAuthServiceError(410, "email_code_expired", "验证码已过期，请重新获取。", True)
        if int(challenge.get("attempt_count") or 0) >= LOCAL_AUTH_EMAIL_CODE_MAX_ATTEMPTS:
            raise LocalAuthServiceError(429, "email_code_attempts_exceeded", "验证码尝试次数过多，请重新获取。", True)

        normalized_code = str(code or "").strip()
        if not normalized_code.isdigit() or len(normalized_code) != LOCAL_AUTH_EMAIL_CODE_LENGTH:
            await self._increment_challenge_attempts(challenge)
            raise LocalAuthServiceError(400, "invalid_request", "验证码格式不正确。", False)

        if self._hash_text(normalized_code) != challenge["code_hash"]:
            await self._increment_challenge_attempts(challenge)
            raise LocalAuthServiceError(401, "email_code_invalid", "验证码不正确。", False)

    async def _load_account_and_challenge(self, email: str, scene: str) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            account = await self._store.get_local_account_by_email(email)
            challenge = await self._store.get_latest_email_challenge(email, scene)
            await self._store.delete_expired_email_challenges()
        except Exception as exc:
            raise self._service_unavailable("本地账号服务暂时不可用，请稍后再试。") from exc

        if account is None:
            raise LocalAuthServiceError(404, "email_not_registered", "该邮箱尚未注册。", False)
        if challenge is None:
            raise LocalAuthServiceError(404, "email_code_not_found", "验证码不存在，请重新获取。", False)
        return account, challenge

    def _normalize_email(self, email: str) -> str:
        normalized = str(email or "").strip().lower()
        if not normalized:
            raise LocalAuthServiceError(400, "invalid_request", "邮箱不能为空。", False)
        if not EMAIL_PATTERN.match(normalized):
            raise LocalAuthServiceError(400, "invalid_request", "邮箱格式不正确。", False)
        return normalized

    def _validate_password(self, password: str) -> None:
        if len(password or "") < LOCAL_AUTH_PASSWORD_MIN_LENGTH:
            raise LocalAuthServiceError(
                400,
                "password_too_short",
                f"密码长度不能少于 {LOCAL_AUTH_PASSWORD_MIN_LENGTH} 位。",
                False,
            )

    def _generate_family_sub(self) -> str:
        return f"local_{uuid4().hex}"

    def _generate_email_code(self) -> str:
        return "".join(secrets.choice("0123456789") for _ in range(LOCAL_AUTH_EMAIL_CODE_LENGTH))

    def _generate_id(self, prefix: str) -> str:
        return f"{prefix}_{uuid4().hex}"

    def _hash_text(self, value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def _service_unavailable(self, message: str) -> LocalAuthServiceError:
        return LocalAuthServiceError(503, "local_auth_unavailable", message, True)

    async def _increment_challenge_attempts(self, challenge: dict[str, Any]) -> None:
        try:
            await self._store.increment_email_challenge_attempts(challenge["challenge_id"])
        except Exception:
            pass

    def _check_rate_limit(self, client_ip: str | None, action: str, max_attempts: int) -> None:
        key = f"{action}:{client_ip or 'unknown'}"
        now = time.time()
        timestamps = _rate_limit_store.setdefault(key, [])
        timestamps[:] = [value for value in timestamps if now - value < LOCAL_AUTH_RATE_LIMIT_WINDOW_SECONDS]
        if len(timestamps) >= max_attempts:
            raise LocalAuthServiceError(429, "rate_limit_exceeded", "请求过于频繁，请稍后再试。", True)
        timestamps.append(now)

    def _is_unique_violation(self, exc: Exception) -> bool:
        return isinstance(exc, UniqueViolationError)
