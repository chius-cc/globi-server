from time import perf_counter
from typing import Any

import asyncpg
from redis.asyncio import Redis

from app.core.config import (
    POSTGRES_DB,
    POSTGRES_HOST,
    POSTGRES_MAX_POOL_SIZE,
    POSTGRES_MIN_POOL_SIZE,
    POSTGRES_PASSWORD,
    POSTGRES_PORT,
    POSTGRES_TIMEOUT,
    POSTGRES_USER,
    REDIS_DB,
    REDIS_HOST,
    REDIS_PASSWORD,
    REDIS_PORT,
    REDIS_TIMEOUT,
    is_postgres_configured,
    is_redis_configured,
)


async def create_postgres_pool() -> asyncpg.Pool | None:
    if not is_postgres_configured():
        return None

    try:
        pool = await asyncpg.create_pool(
            host=POSTGRES_HOST,
            port=POSTGRES_PORT,
            user=POSTGRES_USER,
            password=POSTGRES_PASSWORD,
            database=POSTGRES_DB,
            min_size=POSTGRES_MIN_POOL_SIZE,
            max_size=POSTGRES_MAX_POOL_SIZE,
            timeout=POSTGRES_TIMEOUT,
        )
        async with pool.acquire() as connection:
            await connection.execute("SELECT 1")
        return pool
    except Exception as exc:
        raise RuntimeError(f"PostgreSQL connection failed: {exc}") from exc


async def close_postgres_pool(pool: asyncpg.Pool | None) -> None:
    if pool is not None:
        await pool.close()


async def create_redis_client() -> Redis | None:
    if not is_redis_configured():
        return None

    try:
        client = Redis(
            host=REDIS_HOST,
            port=REDIS_PORT,
            password=REDIS_PASSWORD,
            db=REDIS_DB,
            socket_connect_timeout=REDIS_TIMEOUT,
            socket_timeout=REDIS_TIMEOUT,
            decode_responses=True,
        )
        await client.ping()
        return client
    except Exception as exc:
        raise RuntimeError(f"Redis connection failed: {exc}") from exc


async def close_redis_client(client: Redis | None) -> None:
    if client is not None:
        await client.aclose()


async def check_postgres(pool: asyncpg.Pool | None) -> dict[str, Any]:
    if pool is None:
        return {"status": "not_configured"}

    start = perf_counter()
    try:
        async with pool.acquire() as connection:
            await connection.fetchval("SELECT 1")
        latency_ms = round((perf_counter() - start) * 1000, 2)
        return {"status": "ok", "latency_ms": latency_ms}
    except Exception:
        return {"status": "error"}


async def check_redis(client: Redis | None) -> dict[str, Any]:
    if client is None:
        return {"status": "not_configured"}

    start = perf_counter()
    try:
        pong = await client.ping()
        latency_ms = round((perf_counter() - start) * 1000, 2)
        return {"status": "ok", "latency_ms": latency_ms, "pong": bool(pong)}
    except Exception:
        return {"status": "error"}
