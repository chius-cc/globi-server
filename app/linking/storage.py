from datetime import UTC, datetime
from typing import Any


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS family_profiles (
        family_sub TEXT PRIMARY KEY,
        email TEXT NOT NULL,
        phone TEXT NOT NULL,
        name TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS blind_link_codes (
        code_id TEXT PRIMARY KEY,
        code_hash TEXT NOT NULL UNIQUE,
        family_sub TEXT NOT NULL,
        family_display_name TEXT,
        blind_user_name TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        used_at TIMESTAMPTZ,
        blind_user_id TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_blind_link_codes_family_sub ON blind_link_codes (family_sub, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_blind_link_codes_expires_at ON blind_link_codes (expires_at)",
    """
    CREATE TABLE IF NOT EXISTS blind_users (
        blind_user_id TEXT PRIMARY KEY,
        family_sub TEXT NOT NULL,
        family_display_name TEXT,
        family_phone TEXT,
        blind_user_name TEXT NOT NULL,
        device_label TEXT,
        blind_token_hash TEXT NOT NULL UNIQUE,
        linked_at TIMESTAMPTZ NOT NULL,
        token_expires_at TIMESTAMPTZ NOT NULL,
        last_seen_at TIMESTAMPTZ,
        last_location_at TIMESTAMPTZ
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_blind_users_family_sub ON blind_users (family_sub, linked_at DESC)",
    "ALTER TABLE blind_users ADD COLUMN IF NOT EXISTS family_phone TEXT",
    "ALTER TABLE blind_users ADD COLUMN IF NOT EXISTS token_expires_at TIMESTAMPTZ",
    """
    CREATE TABLE IF NOT EXISTS blind_user_locations (
        blind_user_id TEXT PRIMARY KEY REFERENCES blind_users (blind_user_id) ON DELETE CASCADE,
        latitude DOUBLE PRECISION NOT NULL,
        longitude DOUBLE PRECISION NOT NULL,
        accuracy_meters DOUBLE PRECISION,
        altitude_meters DOUBLE PRECISION,
        speed_mps DOUBLE PRECISION,
        heading_degrees DOUBLE PRECISION,
        provider TEXT,
        battery_level DOUBLE PRECISION,
        is_charging BOOLEAN,
        captured_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    "ALTER TABLE blind_user_locations ADD COLUMN IF NOT EXISTS battery_level DOUBLE PRECISION",
    "ALTER TABLE blind_user_locations ADD COLUMN IF NOT EXISTS is_charging BOOLEAN",
    """
    CREATE TABLE IF NOT EXISTS blind_user_location_logs (
        location_log_id TEXT PRIMARY KEY,
        blind_user_id TEXT NOT NULL REFERENCES blind_users (blind_user_id) ON DELETE CASCADE,
        latitude DOUBLE PRECISION NOT NULL,
        longitude DOUBLE PRECISION NOT NULL,
        accuracy_meters DOUBLE PRECISION,
        altitude_meters DOUBLE PRECISION,
        speed_mps DOUBLE PRECISION,
        heading_degrees DOUBLE PRECISION,
        provider TEXT,
        battery_level DOUBLE PRECISION,
        is_charging BOOLEAN,
        captured_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_blind_location_logs_user_time ON blind_user_location_logs (blind_user_id, captured_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS blind_user_geofences (
        geofence_id TEXT PRIMARY KEY,
        blind_user_id TEXT NOT NULL REFERENCES blind_users (blind_user_id) ON DELETE CASCADE,
        family_sub TEXT NOT NULL,
        label TEXT NOT NULL,
        latitude DOUBLE PRECISION NOT NULL,
        longitude DOUBLE PRECISION NOT NULL,
        radius_meters DOUBLE PRECISION NOT NULL,
        enabled BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_blind_geofences_user ON blind_user_geofences (blind_user_id, enabled)",
    """
    CREATE TABLE IF NOT EXISTS blind_user_sos_events (
        sos_event_id TEXT PRIMARY KEY,
        blind_user_id TEXT NOT NULL REFERENCES blind_users (blind_user_id) ON DELETE CASCADE,
        family_sub TEXT NOT NULL,
        status TEXT NOT NULL,
        message TEXT,
        latitude DOUBLE PRECISION,
        longitude DOUBLE PRECISION,
        accuracy_meters DOUBLE PRECISION,
        battery_level DOUBLE PRECISION,
        is_charging BOOLEAN,
        created_at TIMESTAMPTZ NOT NULL,
        acknowledged_at TIMESTAMPTZ,
        acknowledged_by_family_sub TEXT,
        email_sent_at TIMESTAMPTZ,
        email_error TEXT,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    "ALTER TABLE blind_user_sos_events ADD COLUMN IF NOT EXISTS email_sent_at TIMESTAMPTZ",
    "ALTER TABLE blind_user_sos_events ADD COLUMN IF NOT EXISTS email_error TEXT",
    "CREATE INDEX IF NOT EXISTS idx_blind_sos_events_family_status ON blind_user_sos_events (family_sub, status, created_at DESC)",
]


USER_WITH_LOCATION_COLUMNS = """
SELECT
    bu.blind_user_id,
    bu.family_sub,
    bu.family_display_name,
    bu.family_phone,
    bu.blind_user_name,
    bu.device_label,
    bu.linked_at,
    bu.last_seen_at,
    bu.last_location_at,
    loc.latitude AS location_latitude,
    loc.longitude AS location_longitude,
    loc.accuracy_meters AS location_accuracy_meters,
    loc.altitude_meters AS location_altitude_meters,
    loc.speed_mps AS location_speed_mps,
    loc.heading_degrees AS location_heading_degrees,
    loc.provider AS location_provider,
    loc.battery_level AS location_battery_level,
    loc.is_charging AS location_is_charging,
    loc.captured_at AS location_captured_at,
    loc.updated_at AS location_updated_at
FROM blind_users bu
LEFT JOIN blind_user_locations loc ON loc.blind_user_id = bu.blind_user_id
"""


async def init_linking_schema(pool: Any) -> None:
    async with pool.acquire() as connection:
        for statement in SCHEMA_STATEMENTS:
            await connection.execute(statement)


class BlindLinkStore:
    def __init__(self, pool: Any):
        self._pool = pool

    async def get_family_profile(self, family_sub: str) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            SELECT family_sub, email, phone, name, created_at, updated_at
            FROM family_profiles
            WHERE family_sub = $1
            """,
            family_sub,
        )
        return dict(row) if row is not None else None

    async def upsert_family_profile(
        self,
        *,
        family_sub: str,
        email: str,
        phone: str,
        name: str,
        now: datetime,
    ) -> dict[str, Any]:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    INSERT INTO family_profiles (family_sub, email, phone, name, created_at, updated_at)
                    VALUES ($1, $2, $3, $4, $5, $5)
                    ON CONFLICT (family_sub) DO UPDATE SET
                        email = EXCLUDED.email,
                        phone = EXCLUDED.phone,
                        name = EXCLUDED.name,
                        updated_at = EXCLUDED.updated_at
                    RETURNING family_sub, email, phone, name, created_at, updated_at
                    """,
                    family_sub,
                    email,
                    phone,
                    name,
                    now,
                )
                await connection.execute(
                    """
                    UPDATE blind_users
                    SET family_display_name = $2, family_phone = $3
                    WHERE family_sub = $1
                    """,
                    family_sub,
                    name,
                    phone,
                )
        return dict(row)

    async def create_link_code(
        self,
        *,
        code_id: str,
        code_hash: str,
        family_sub: str,
        family_display_name: str | None,
        blind_user_name: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> dict[str, Any]:
        row = await self._pool.fetchrow(
            """
            INSERT INTO blind_link_codes (
                code_id,
                code_hash,
                family_sub,
                family_display_name,
                blind_user_name,
                created_at,
                expires_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            RETURNING code_id, family_sub, family_display_name, blind_user_name, created_at, expires_at, used_at, blind_user_id
            """,
            code_id,
            code_hash,
            family_sub,
            family_display_name,
            blind_user_name,
            created_at,
            expires_at,
        )
        return dict(row)

    async def redeem_link_code(
        self,
        *,
        code_hash: str,
        blind_user_id: str,
        blind_token_hash: str,
        device_label: str | None,
        linked_at: datetime,
        token_expires_at: datetime,
    ) -> dict[str, Any]:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                profile = await connection.fetchrow(
                    """
                    SELECT family_sub, phone, name
                    FROM family_profiles
                    WHERE family_sub = (
                        SELECT family_sub FROM blind_link_codes WHERE code_hash = $1
                    )
                    """,
                    code_hash,
                )
                row = await connection.fetchrow(
                    """
                    SELECT code_id, family_sub, family_display_name, blind_user_name, expires_at, used_at
                    FROM blind_link_codes
                    WHERE code_hash = $1
                    FOR UPDATE
                    """,
                    code_hash,
                )
                if row is None:
                    return {"status": "invalid"}

                if row["used_at"] is not None:
                    return {"status": "used", "blind_user_name": row["blind_user_name"]}

                if row["expires_at"] <= linked_at:
                    return {
                        "status": "expired",
                        "blind_user_name": row["blind_user_name"],
                        "expires_at": row["expires_at"],
                    }

                await connection.execute(
                    """
                    INSERT INTO blind_users (
                        blind_user_id,
                        family_sub,
                        family_display_name,
                        family_phone,
                        blind_user_name,
                        device_label,
                        blind_token_hash,
                        linked_at,
                        token_expires_at,
                        last_seen_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $8)
                    """,
                    blind_user_id,
                    row["family_sub"],
                    profile["name"] if profile is not None else row["family_display_name"],
                    profile["phone"] if profile is not None else None,
                    row["blind_user_name"],
                    device_label,
                    blind_token_hash,
                    linked_at,
                    token_expires_at,
                )
                await connection.execute(
                    """
                    UPDATE blind_link_codes
                    SET used_at = $1, blind_user_id = $2
                    WHERE code_id = $3
                    """,
                    linked_at,
                    blind_user_id,
                    row["code_id"],
                )
                blind_user = await connection.fetchrow(
                    """
                    SELECT blind_user_id, blind_user_name, family_display_name, family_phone, device_label, linked_at, last_seen_at, last_location_at
                    FROM blind_users
                    WHERE blind_user_id = $1
                    """,
                    blind_user_id,
                )

        return {"status": "redeemed", "blind_user": dict(blind_user)}

    async def get_blind_user_by_token_hash(self, blind_token_hash: str) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            SELECT blind_user_id, family_sub, family_display_name, family_phone, blind_user_name, device_label, linked_at, token_expires_at, last_seen_at, last_location_at
            FROM blind_users
            WHERE blind_token_hash = $1
            """,
            blind_token_hash,
        )
        return dict(row) if row is not None else None

    async def update_last_seen(self, blind_user_id: str, seen_at: datetime) -> None:
        await self._pool.execute(
            "UPDATE blind_users SET last_seen_at = $1 WHERE blind_user_id = $2",
            seen_at,
            blind_user_id,
        )

    async def upsert_location(
        self,
        *,
        blind_user_id: str,
        latitude: float,
        longitude: float,
        accuracy_meters: float | None,
        altitude_meters: float | None,
        speed_mps: float | None,
        heading_degrees: float | None,
        provider: str | None,
        battery_level: float | None,
        is_charging: bool | None,
        captured_at: datetime,
        updated_at: datetime,
    ) -> None:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    INSERT INTO blind_user_locations (
                        blind_user_id,
                        latitude,
                        longitude,
                        accuracy_meters,
                        altitude_meters,
                        speed_mps,
                        heading_degrees,
                        provider,
                        battery_level,
                        is_charging,
                        captured_at,
                        updated_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
                    ON CONFLICT (blind_user_id) DO UPDATE SET
                        latitude = EXCLUDED.latitude,
                        longitude = EXCLUDED.longitude,
                        accuracy_meters = EXCLUDED.accuracy_meters,
                        altitude_meters = EXCLUDED.altitude_meters,
                        speed_mps = EXCLUDED.speed_mps,
                        heading_degrees = EXCLUDED.heading_degrees,
                        provider = EXCLUDED.provider,
                        battery_level = EXCLUDED.battery_level,
                        is_charging = EXCLUDED.is_charging,
                        captured_at = EXCLUDED.captured_at,
                        updated_at = EXCLUDED.updated_at
                    """,
                    blind_user_id,
                    latitude,
                    longitude,
                    accuracy_meters,
                    altitude_meters,
                    speed_mps,
                    heading_degrees,
                    provider,
                    battery_level,
                    is_charging,
                    captured_at,
                    updated_at,
                )
                await connection.execute(
                    """
                    INSERT INTO blind_user_location_logs (
                        location_log_id,
                        blind_user_id,
                        latitude,
                        longitude,
                        accuracy_meters,
                        altitude_meters,
                        speed_mps,
                        heading_degrees,
                        provider,
                        battery_level,
                        is_charging,
                        captured_at,
                        created_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
                    """,
                    f"loc_log_{blind_user_id}_{int(updated_at.timestamp() * 1000000)}",
                    blind_user_id,
                    latitude,
                    longitude,
                    accuracy_meters,
                    altitude_meters,
                    speed_mps,
                    heading_degrees,
                    provider,
                    battery_level,
                    is_charging,
                    captured_at,
                    updated_at,
                )
                await connection.execute(
                    """
                    UPDATE blind_users
                    SET last_seen_at = $1, last_location_at = $2
                    WHERE blind_user_id = $3
                    """,
                    updated_at,
                    captured_at,
                    blind_user_id,
                )

    async def list_family_blind_users(self, family_sub: str) -> list[dict[str, Any]]:
        rows = await self._pool.fetch(
            f"""
            {USER_WITH_LOCATION_COLUMNS}
            WHERE bu.family_sub = $1
            ORDER BY bu.linked_at DESC
            """,
            family_sub,
        )
        return [dict(row) for row in rows]

    async def get_family_blind_user(self, family_sub: str, blind_user_id: str) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            f"""
            {USER_WITH_LOCATION_COLUMNS}
            WHERE bu.family_sub = $1 AND bu.blind_user_id = $2
            """,
            family_sub,
            blind_user_id,
        )
        return dict(row) if row is not None else None

    async def list_location_history(self, blind_user_id: str, since: datetime, limit: int) -> list[dict[str, Any]]:
        rows = await self._pool.fetch(
            """
            SELECT
                latitude,
                longitude,
                accuracy_meters,
                altitude_meters,
                speed_mps,
                heading_degrees,
                provider,
                battery_level,
                is_charging,
                captured_at,
                created_at AS updated_at
            FROM blind_user_location_logs
            WHERE blind_user_id = $1 AND captured_at >= $2
            ORDER BY captured_at ASC
            LIMIT $3
            """,
            blind_user_id,
            since,
            limit,
        )
        return [dict(row) for row in rows]

    async def list_geofences(self, family_sub: str, blind_user_id: str) -> list[dict[str, Any]]:
        rows = await self._pool.fetch(
            """
            SELECT geofence_id, blind_user_id, label, latitude, longitude, radius_meters, enabled, created_at, updated_at
            FROM blind_user_geofences
            WHERE family_sub = $1 AND blind_user_id = $2
            ORDER BY created_at DESC
            """,
            family_sub,
            blind_user_id,
        )
        return [dict(row) for row in rows]

    async def create_geofence(
        self,
        *,
        geofence_id: str,
        family_sub: str,
        blind_user_id: str,
        label: str,
        latitude: float,
        longitude: float,
        radius_meters: float,
        enabled: bool,
        now: datetime,
    ) -> dict[str, Any]:
        row = await self._pool.fetchrow(
            """
            INSERT INTO blind_user_geofences (
                geofence_id, blind_user_id, family_sub, label, latitude, longitude, radius_meters, enabled, created_at, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $9)
            RETURNING geofence_id, blind_user_id, label, latitude, longitude, radius_meters, enabled, created_at, updated_at
            """,
            geofence_id,
            blind_user_id,
            family_sub,
            label,
            latitude,
            longitude,
            radius_meters,
            enabled,
            now,
        )
        return dict(row)

    async def delete_geofence(self, family_sub: str, blind_user_id: str, geofence_id: str) -> bool:
        row = await self._pool.fetchrow(
            """
            DELETE FROM blind_user_geofences
            WHERE family_sub = $1 AND blind_user_id = $2 AND geofence_id = $3
            RETURNING geofence_id
            """,
            family_sub,
            blind_user_id,
            geofence_id,
        )
        return row is not None

    async def list_enabled_geofences_for_blind_user(self, blind_user_id: str) -> list[dict[str, Any]]:
        rows = await self._pool.fetch(
            """
            SELECT geofence_id, blind_user_id, label, latitude, longitude, radius_meters, enabled, created_at, updated_at
            FROM blind_user_geofences
            WHERE blind_user_id = $1 AND enabled = TRUE
            """,
            blind_user_id,
        )
        return [dict(row) for row in rows]

    async def create_sos_event(
        self,
        *,
        sos_event_id: str,
        blind_user_id: str,
        family_sub: str,
        message: str | None,
        latitude: float | None,
        longitude: float | None,
        accuracy_meters: float | None,
        battery_level: float | None,
        is_charging: bool | None,
        now: datetime,
    ) -> dict[str, Any]:
        row = await self._pool.fetchrow(
            """
            INSERT INTO blind_user_sos_events (
                sos_event_id,
                blind_user_id,
                family_sub,
                status,
                message,
                latitude,
                longitude,
                accuracy_meters,
                battery_level,
                is_charging,
                created_at,
                updated_at
            )
            VALUES ($1, $2, $3, 'active', $4, $5, $6, $7, $8, $9, $10, $10)
            RETURNING sos_event_id, blind_user_id, family_sub, status, message, latitude, longitude, accuracy_meters, battery_level, is_charging, created_at, acknowledged_at, email_sent_at, email_error, updated_at
            """,
            sos_event_id,
            blind_user_id,
            family_sub,
            message,
            latitude,
            longitude,
            accuracy_meters,
            battery_level,
            is_charging,
            now,
        )
        return dict(row)

    async def list_sos_events(self, family_sub: str, status: str | None = "active", limit: int = 100) -> list[dict[str, Any]]:
        status_filter = "" if status is None else "AND sos.status = $2"
        limit_arg = 2 if status is None else 3
        args: list[Any] = [family_sub]
        if status is not None:
            args.append(status)
        args.append(limit)
        rows = await self._pool.fetch(
            f"""
            SELECT
                sos.sos_event_id,
                sos.blind_user_id,
                bu.blind_user_name,
                bu.family_display_name,
                sos.status,
                sos.message,
                sos.latitude,
                sos.longitude,
                sos.accuracy_meters,
                sos.battery_level,
                sos.is_charging,
                sos.created_at,
                sos.acknowledged_at,
                sos.email_sent_at,
                sos.email_error,
                sos.updated_at
            FROM blind_user_sos_events sos
            JOIN blind_users bu ON bu.blind_user_id = sos.blind_user_id
            WHERE sos.family_sub = $1 {status_filter}
            ORDER BY sos.created_at DESC
            LIMIT ${limit_arg}
            """,
            *args,
        )
        return [dict(row) for row in rows]

    async def acknowledge_sos_event(self, family_sub: str, sos_event_id: str, now: datetime) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            UPDATE blind_user_sos_events sos
            SET status = 'acknowledged',
                acknowledged_at = $3,
                acknowledged_by_family_sub = $1,
                updated_at = $3
            FROM blind_users bu
            WHERE sos.blind_user_id = bu.blind_user_id
              AND sos.family_sub = $1
              AND sos.sos_event_id = $2
            RETURNING
                sos.sos_event_id,
                sos.blind_user_id,
                bu.blind_user_name,
                bu.family_display_name,
                sos.status,
                sos.message,
                sos.latitude,
                sos.longitude,
                sos.accuracy_meters,
                sos.battery_level,
                sos.is_charging,
                sos.created_at,
                sos.acknowledged_at,
                sos.email_sent_at,
                sos.email_error,
                sos.updated_at
            """,
            family_sub,
            sos_event_id,
            now,
        )
        return dict(row) if row is not None else None

    async def update_sos_email_status(
        self,
        sos_event_id: str,
        *,
        email_sent_at: datetime | None,
        email_error: str | None,
        updated_at: datetime,
    ) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            """
            UPDATE blind_user_sos_events sos
            SET email_sent_at = $2,
                email_error = $3,
                updated_at = $4
            FROM blind_users bu
            WHERE sos.blind_user_id = bu.blind_user_id
              AND sos.sos_event_id = $1
            RETURNING
                sos.sos_event_id,
                sos.blind_user_id,
                bu.blind_user_name,
                bu.family_display_name,
                sos.status,
                sos.message,
                sos.latitude,
                sos.longitude,
                sos.accuracy_meters,
                sos.battery_level,
                sos.is_charging,
                sos.created_at,
                sos.acknowledged_at,
                sos.email_sent_at,
                sos.email_error,
                sos.updated_at
            """,
            sos_event_id,
            email_sent_at,
            email_error,
            updated_at,
        )
        return dict(row) if row is not None else None

    async def delete_family_blind_user(self, family_sub: str, blind_user_id: str) -> bool:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    DELETE FROM blind_users
                    WHERE family_sub = $1 AND blind_user_id = $2
                    RETURNING blind_user_id
                    """,
                    family_sub,
                    blind_user_id,
                )
                if row is None:
                    return False
                await connection.execute(
                    "DELETE FROM blind_user_locations WHERE blind_user_id = $1",
                    blind_user_id,
                )
                await connection.execute(
                    "DELETE FROM blind_link_codes WHERE blind_user_id = $1",
                    blind_user_id,
                )
        return True

    async def cleanup_expired_link_codes(self) -> None:
        await self._pool.execute(
            "DELETE FROM blind_link_codes WHERE used_at IS NULL AND expires_at < $1",
            datetime.now(UTC),
        )
