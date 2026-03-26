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

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api.auth import router as auth_router
from app.api.document_notes import router as document_notes_router
from app.api.health import router as health_router
from app.api.integrations import router as integrations_router
from app.api.query import router as query_router
from app.api.rbac_admin import router as rbac_router
from app.api.structured_outputs import router as structured_outputs_router
from app.api.tenants import router as tenants_router
from app.api.upload import router as upload_router
from app.api.voice import router as voice_router
# Team collaboration routers
from app.api.projects import router as projects_router
from app.api.sharing import router as sharing_router
from app.api.annotations import router as annotations_router
from app.core.config import get_settings
from app.core.database import get_async_sessionmaker, init_db
from app.core.logging import configure_logging, register_observability, register_request_logging_middleware
from app.core.middleware import TenantMiddleware
from app.core.rate_limiter import RateLimitMiddleware
from app.core.security_headers import SecurityHeadersMiddleware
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
        logger = logging.getLogger("voicepm.startup")
        logger.info(
            f"Requeuing {len(documents)} incomplete documents (Celery available: {use_celery})")

        for document in documents:
            if document.status == "completed":
                continue
            if int(document.progress or 0) >= 100:
                # If progress is 100% but status is not completed, mark as failed
                document.status = "failed"
                document.error_message = "Document processing stuck at 100%. Please contact support."
                continue

            stored_name = f"{document.id}_{Path(document.filename).name}"
            file_path = settings.upload_dir / stored_name
            if not file_path.exists():
                document.status = "failed"
                document.error_message = "Uploaded file missing on server; please re-upload."
                continue

            # Reset status to processing and requeue
            document.status = "processing"
            document.progress = 0
            document.error_message = None
            if use_celery:
                process_document.delay(str(document.id), str(file_path))
            else:
                # Use asyncio.create_task instead of background_tasks for better error handling
                asyncio.create_task(_reprocess_document(
                    str(document.id), str(file_path)))

        await session.commit()
        logger.info(f"Successfully requeued {len(documents)} documents")


async def _reprocess_document(document_id: str, file_path: str) -> None:
    """Reprocess a document with timeout and error handling."""
    try:
        from app.workers.tasks import process_document
        async with asyncio.timeout(1800):  # 30 minutes timeout
            await asyncio.get_event_loop().run_in_executor(
                None, process_document, document_id, file_path
            )
    except asyncio.TimeoutError:
        logging.getLogger("voicepm.startup").error(
            f"Reprocessing timed out document_id={document_id}")
        sessionmaker_ = get_async_sessionmaker()
        async with sessionmaker_() as session:
            from app.repositories.document_repo import DocumentRepository
            repo = DocumentRepository(session)
            await repo.update_document_status(
                document_id,
                status="failed",
                error_message="Reprocessing timed out after 30 minutes."
            )
    except Exception as e:
        logging.getLogger("voicepm.startup").exception(
            f"Reprocessing failed document_id={document_id}: {e}")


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
            logging.getLogger("voicepm.startup").exception(
                "Requeue incomplete documents failed")
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        openapi_version="3.1.0",
        lifespan=lifespan,
    )

    # Configure CORS
    # Note: When using cookies, allow_origins cannot be ["*"] and allow_credentials must be True
    if settings.environment == "development" and settings.cors_allow_all:
        # In development with allow_all, use specific origins instead of "*" for cookie support
        allow_origins = settings.cors_allow_origins
        allow_methods = settings.cors_allow_methods
        allow_headers = settings.cors_allow_headers
        expose_headers = ["X-Request-ID"]
    else:
        allow_origins = settings.cors_allow_origins
        allow_methods = settings.cors_allow_methods
        allow_headers = settings.cors_allow_headers
        expose_headers = ["X-Request-ID"]  # Limited, not "*"

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=True,
        allow_methods=allow_methods,
        allow_headers=allow_headers,
        expose_headers=expose_headers,
        max_age=settings.cors_max_age,
    )

    # Add rate limiting middleware (early in stack)
    app.add_middleware(RateLimitMiddleware, enabled=True)

    # Add security headers middleware
    app.add_middleware(SecurityHeadersMiddleware)

    # Add tenant middleware (must be after CORS)
    app.add_middleware(TenantMiddleware)

    # Add comprehensive request logging middleware (must be after CORS and tenant)
    register_request_logging_middleware(app)

    # Add exception handler to ensure CORS headers are present even on errors
    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        logger = logging.getLogger(__name__)
        logger.exception(f"Unhandled exception: {exc}")

        # Return error with CORS headers (middleware will add them)
        return JSONResponse(
            status_code=500,
            content={"detail": f"Internal server error: {str(exc)}"},
        )

    register_observability(app)
    app.include_router(auth_router)
    app.include_router(health_router)
    app.include_router(rbac_router)
    app.include_router(tenants_router)
    app.include_router(document_notes_router)
    app.include_router(upload_router)
    app.include_router(query_router)
    app.include_router(voice_router)
    app.include_router(structured_outputs_router)
    # Team collaboration routers
    app.include_router(projects_router)
    app.include_router(sharing_router)
    app.include_router(annotations_router)
    # Phase 4: External integrations
    app.include_router(integrations_router)
    # Admin routers
    from app.api.admin import router as admin_router
    app.include_router(admin_router)
    return app


app = create_app()
