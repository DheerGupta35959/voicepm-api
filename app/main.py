from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
import logging
import multiprocessing
import os
from pathlib import Path

# Required for uvicorn reload to work properly with Python 3.13+
if __name__ == '__main__':
    multiprocessing.freeze_support()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.query import router as query_router
from app.api.rbac_admin import router as rbac_router
from app.api.structured_outputs import router as structured_outputs_router
from app.api.tenants import router as tenants_router
from app.api.upload import router as upload_router
from app.api.voice import router as voice_router
from app.core.config import get_settings
from app.core.database import get_async_sessionmaker, init_db
from app.core.logging import configure_logging, register_observability
from app.models.document import Document


async def requeue_incomplete_documents() -> None:
    settings = get_settings()
    sessionmaker_ = get_async_sessionmaker()
    async with sessionmaker_() as session:
        result = await session.execute(select(Document).where(Document.status.in_(("pending", "processing"))))
        documents = list(result.scalars().all())
        if not documents:
            return

        from app.workers.tasks import celery_worker_available, process_document

        use_celery = celery_worker_available()

        for document in documents:
            if document.status == "completed":
                continue
            if int(document.progress or 0) >= 100:
                continue

            stored_name = f"{document.id}_{Path(document.filename).name}"
            file_path = settings.upload_dir / stored_name
            if not file_path.exists():
                document.status = "failed"
                document.error_message = "Uploaded file missing on server; please re-upload."
                continue

            document.status = "processing"
            document.progress = 0
            document.error_message = None
            if use_celery:
                process_document.delay(str(document.id), str(file_path))
            else:
                asyncio.create_task(asyncio.to_thread(process_document, str(document.id), str(file_path)))

        await session.commit()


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
    if settings.environment != "test" and os.environ.get("PYTEST_CURRENT_TEST") is None:
        try:
            await requeue_incomplete_documents()
        except Exception:
            logging.getLogger("voicepm.startup").exception("Requeue incomplete documents failed")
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
    app.include_router(structured_outputs_router)
    return app


app = create_app()
