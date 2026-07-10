from datetime import UTC, datetime
from typing import Any


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS local_family_accounts (
        family_sub TEXT PRIMARY KEY,
        email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        email_verified_at TIMESTAMPTZ,
        password_changed_at TIMESTAMPTZ,
        last_login_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS local_auth_refresh_tokens (
        token_id TEXT PRIMARY KEY,
        family_sub TEXT NOT NULL REFERENCES local_family_accounts (family_sub) ON DELETE CASCADE,
        token_hash TEXT NOT NULL UNIQUE,
        issued_at TIMESTAMPTZ NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        revoked_at TIMESTAMPTZ,
        replaced_by_token_id TEXT,
        user_agent TEXT,
        client_ip TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_local_auth_refresh_tokens_family_sub ON local_auth_refresh_tokens (family_sub, issued_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_local_auth_refresh_tokens_expires_at ON local_auth_refresh_tokens (expires_at)",
    """
    CREATE TABLE IF NOT EXISTS local_auth_email_challenges (
        challenge_id TEXT PRIMARY KEY,
        email TEXT NOT NULL,
        family_sub TEXT REFERENCES local_family_accounts (family_sub) ON DELETE CASCADE,
        scene TEXT NOT NULL,
        code_hash TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        consumed_at TIMESTAMPTZ,
        attempt_count INTEGER NOT NULL DEFAULT 0,
        last_sent_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_local_auth_email_challenges_email_scene ON local_auth_email_challenges (email, scene, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_local_auth_email_challenges_expires_at ON local_auth_email_challenges (expires_at)",
    """
    CREATE TABLE IF NOT EXISTS oauth_accounts (
        provider TEXT NOT NULL,
        provider_user_id TEXT NOT NULL,
        family_sub TEXT NOT NULL REFERENCES local_family_accounts (family_sub) ON DELETE CASCADE,
        email TEXT,
        name TEXT,
        avatar_url TEXT,
        created_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (provider, provider_user_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_oauth_accounts_family_sub ON oauth_accounts (family_sub)",
    "CREATE INDEX IF NOT EXISTS idx_oauth_accounts_provider ON oauth_accounts (provider, provider_user_id)",
]


async def init_auth_schema(pool: Any) -> None:
    async with pool.acquire() as connection:
        for statement in SCHEMA_STATEMENTS:
            await connection.execute(statement)


class LocalAuthStore:
    def __init__(self, pool: Any):
        self._pool = pool

    async def get_local_account_by_email(self, email: str) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            SELECT family_sub, email, password_hash, email_verified_at, password_changed_at, last_login_at, created_at, updated_at
            FROM local_family_accounts
            WHERE email = $1
            """,
            email,
        )
        return dict(row) if row is not None else None

    async def get_local_account_by_family_sub(self, family_sub: str) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            SELECT family_sub, email, password_hash, email_verified_at, password_changed_at, last_login_at, created_at, updated_at
            FROM local_family_accounts
            WHERE family_sub = $1
            """,
            family_sub,
        )
        return dict(row) if row is not None else None

    async def create_local_account(
        self,
        *,
        family_sub: str,
        email: str,
        password_hash: str,
        now: datetime,
    ) -> dict[str, Any]:
        row = await self._pool.fetchrow(
            """
            INSERT INTO local_family_accounts (
                family_sub,
                email,
                password_hash,
                created_at,
                updated_at
            )
            VALUES ($1, $2, $3, $4, $4)
            RETURNING family_sub, email, password_hash, email_verified_at, password_changed_at, last_login_at, created_at, updated_at
            """,
            family_sub,
            email,
            password_hash,
            now,
        )
        return dict(row)

    async def verify_account_email(self, family_sub: str, verified_at: datetime) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            UPDATE local_family_accounts
            SET email_verified_at = COALESCE(email_verified_at, $2), updated_at = $2
            WHERE family_sub = $1
            RETURNING family_sub, email, password_hash, email_verified_at, password_changed_at, last_login_at, created_at, updated_at
            """,
            family_sub,
            verified_at,
        )
        return dict(row) if row is not None else None

    async def update_password(self, family_sub: str, password_hash: str, changed_at: datetime) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            UPDATE local_family_accounts
            SET password_hash = $2, password_changed_at = $3, updated_at = $3
            WHERE family_sub = $1
            RETURNING family_sub, email, password_hash, email_verified_at, password_changed_at, last_login_at, created_at, updated_at
            """,
            family_sub,
            password_hash,
            changed_at,
        )
        return dict(row) if row is not None else None

    async def update_last_login(self, family_sub: str, logged_in_at: datetime) -> None:
        await self._pool.execute(
            """
            UPDATE local_family_accounts
            SET last_login_at = $2, updated_at = $2
            WHERE family_sub = $1
            """,
            family_sub,
            logged_in_at,
        )

    async def create_refresh_token(
        self,
        *,
        token_id: str,
        family_sub: str,
        token_hash: str,
        issued_at: datetime,
        expires_at: datetime,
        user_agent: str | None,
        client_ip: str | None,
    ) -> dict[str, Any]:
        row = await self._pool.fetchrow(
            """
            INSERT INTO local_auth_refresh_tokens (
                token_id,
                family_sub,
                token_hash,
                issued_at,
                expires_at,
                user_agent,
                client_ip
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            RETURNING token_id, family_sub, token_hash, issued_at, expires_at, revoked_at, replaced_by_token_id, user_agent, client_ip
            """,
            token_id,
            family_sub,
            token_hash,
            issued_at,
            expires_at,
            user_agent,
            client_ip,
        )
        return dict(row)

    async def get_refresh_token_by_hash(self, token_hash: str) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            SELECT token_id, family_sub, token_hash, issued_at, expires_at, revoked_at, replaced_by_token_id, user_agent, client_ip
            FROM local_auth_refresh_tokens
            WHERE token_hash = $1
            """,
            token_hash,
        )
        return dict(row) if row is not None else None

    async def rotate_refresh_token(
        self,
        *,
        current_token_id: str,
        rotated_at: datetime,
        replacement_token_id: str,
    ) -> None:
        await self._pool.execute(
            """
            UPDATE local_auth_refresh_tokens
            SET revoked_at = $2, replaced_by_token_id = $3
            WHERE token_id = $1
            """,
            current_token_id,
            rotated_at,
            replacement_token_id,
        )

    async def revoke_refresh_token(self, token_id: str, revoked_at: datetime) -> None:
        await self._pool.execute(
            """
            UPDATE local_auth_refresh_tokens
            SET revoked_at = COALESCE(revoked_at, $2)
            WHERE token_id = $1
            """,
            token_id,
            revoked_at,
        )

    async def revoke_all_refresh_tokens_for_family_sub(
        self,
        family_sub: str,
        revoked_at: datetime,
        *,
        except_token_id: str | None = None,
    ) -> None:
        if except_token_id:
            await self._pool.execute(
                """
                UPDATE local_auth_refresh_tokens
                SET revoked_at = COALESCE(revoked_at, $2)
                WHERE family_sub = $1 AND token_id <> $3
                """,
                family_sub,
                revoked_at,
                except_token_id,
            )
            return

        await self._pool.execute(
            """
            UPDATE local_auth_refresh_tokens
            SET revoked_at = COALESCE(revoked_at, $2)
            WHERE family_sub = $1
            """,
            family_sub,
            revoked_at,
        )

    async def create_email_challenge(
        self,
        *,
        challenge_id: str,
        email: str,
        family_sub: str | None,
        scene: str,
        code_hash: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> dict[str, Any]:
        row = await self._pool.fetchrow(
            """
            INSERT INTO local_auth_email_challenges (
                challenge_id,
                email,
                family_sub,
                scene,
                code_hash,
                created_at,
                expires_at,
                last_sent_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $6)
            RETURNING challenge_id, email, family_sub, scene, code_hash, created_at, expires_at, consumed_at, attempt_count, last_sent_at
            """,
            challenge_id,
            email,
            family_sub,
            scene,
            code_hash,
            created_at,
            expires_at,
        )
        return dict(row)

    async def get_latest_email_challenge(self, email: str, scene: str) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            SELECT challenge_id, email, family_sub, scene, code_hash, created_at, expires_at, consumed_at, attempt_count, last_sent_at
            FROM local_auth_email_challenges
            WHERE email = $1 AND scene = $2
            ORDER BY created_at DESC
            LIMIT 1
            """,
            email,
            scene,
        )
        return dict(row) if row is not None else None

    async def increment_email_challenge_attempts(self, challenge_id: str) -> None:
        await self._pool.execute(
            """
            UPDATE local_auth_email_challenges
            SET attempt_count = attempt_count + 1
            WHERE challenge_id = $1
            """,
            challenge_id,
        )

    async def consume_email_challenge(self, challenge_id: str, consumed_at: datetime) -> None:
        await self._pool.execute(
            """
            UPDATE local_auth_email_challenges
            SET consumed_at = COALESCE(consumed_at, $2)
            WHERE challenge_id = $1
            """,
            challenge_id,
            consumed_at,
        )

    async def get_oauth_account(self, provider: str, provider_user_id: str) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            SELECT provider, provider_user_id, family_sub, email, name, avatar_url, created_at
            FROM oauth_accounts
            WHERE provider = $1 AND provider_user_id = $2
            """,
            provider,
            provider_user_id,
        )
        return dict(row) if row is not None else None

    async def create_oauth_account(
        self,
        *,
        provider: str,
        provider_user_id: str,
        family_sub: str,
        email: str | None,
        name: str | None,
        avatar_url: str | None,
        now: datetime,
    ) -> dict[str, Any]:
        row = await self._pool.fetchrow(
            """
            INSERT INTO oauth_accounts (provider, provider_user_id, family_sub, email, name, avatar_url, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            RETURNING provider, provider_user_id, family_sub, email, name, avatar_url, created_at
            """,
            provider,
            provider_user_id,
            family_sub,
            email,
            name,
            avatar_url,
            now,
        )
        return dict(row)

    async def list_oauth_accounts(self, family_sub: str) -> list[dict[str, Any]]:
        rows = await self._pool.fetch(
            """
            SELECT provider, provider_user_id, email, name, avatar_url, created_at
            FROM oauth_accounts
            WHERE family_sub = $1
            ORDER BY created_at DESC
            """,
            family_sub,
        )
        return [dict(row) for row in rows]

    async def delete_expired_email_challenges(self) -> None:
        await self._pool.execute(
            "DELETE FROM local_auth_email_challenges WHERE expires_at < $1",
            datetime.now(UTC),
        )

    async def delete_expired_refresh_tokens(self) -> None:
        await self._pool.execute(
            "DELETE FROM local_auth_refresh_tokens WHERE expires_at < $1",
            datetime.now(UTC),
        )
