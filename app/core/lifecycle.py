from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.connections import (
    close_postgres_pool,
    close_redis_client,
    create_postgres_pool,
    create_redis_client,
)
from app.auth.storage import init_auth_schema
from app.linking.storage import init_linking_schema


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.postgres_pool = await create_postgres_pool()
    app.state.redis = await create_redis_client()

    if app.state.postgres_pool is not None:
        await init_auth_schema(app.state.postgres_pool)
        await init_linking_schema(app.state.postgres_pool)

    try:
        yield
    finally:
        await close_redis_client(app.state.redis)
        await close_postgres_pool(app.state.postgres_pool)
