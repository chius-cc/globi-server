from app.admin.routes import router as admin_router
from app.assistant.routes import router as assistant_router
from fastapi import FastAPI

from app.auth.routes import router as auth_router
from app.core.lifecycle import lifespan
from app.linking.routes import router as linking_router
from app.system.routes import router as system_router

app = FastAPI(
    title="Globi-V Server",
description="Globi backend with local auth and multi-platform OAuth (GitHub, Microsoft, QQ).",
version="0.1.0",
    lifespan=lifespan,
)

app.include_router(admin_router)
app.include_router(assistant_router)
app.include_router(linking_router)
app.include_router(system_router)
app.include_router(auth_router)
