from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.core.connections import check_postgres, check_redis

router = APIRouter()


@router.get("/api/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/health/ready")
async def ready(request: Request):
    postgres = await check_postgres(getattr(request.app.state, "postgres_pool", None))
    redis = await check_redis(getattr(request.app.state, "redis", None))

    services = {"postgres": postgres, "redis": redis}
    all_ready = all(service.get("status") == "ok" for service in services.values())
    payload = {"status": "ok" if all_ready else "degraded", "services": services}

    if all_ready:
        return payload

    return JSONResponse(status_code=503, content=payload)
