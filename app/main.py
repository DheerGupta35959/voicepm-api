from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import multiprocessing

# Required for uvicorn reload to work properly with Python 3.13+
if __name__ == '__main__':
    multiprocessing.freeze_support()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.query import router as query_router
from app.api.rbac_admin import router as rbac_router
from app.api.tenants import router as tenants_router
from app.api.upload import router as upload_router
from app.api.voice import router as voice_router
from app.core.config import get_settings
from app.core.database import init_db
from app.core.logging import configure_logging, register_observability


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging()
    settings = get_settings()
    try:
        await init_db()
    except Exception:
        logging.getLogger("voicepm.startup").exception("Database init failed")
        if settings.environment != "development":
            raise
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        openapi_version="3.1.0",
        lifespan=lifespan,
    )
    
    # Configure CORS
    if settings.cors_allow_all or settings.environment == "development":
        # Allow all origins in development mode or when explicitly enabled
        allow_origins = ["*"]
    else:
        allow_origins = settings.cors_allow_origins
    
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )
    register_observability(app)
    app.include_router(auth_router)
    app.include_router(health_router)
    app.include_router(rbac_router)
    app.include_router(tenants_router)
    app.include_router(upload_router)
    app.include_router(query_router)
    app.include_router(voice_router)
    return app


app = create_app()
