import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.file_routes import router as file_router
from backend.api.patch_routes import router as patch_router
from backend.api.repository_routes import router as repository_router
from backend.api.task_routes import router as task_router
from backend.config import get_settings
from backend.core.exceptions import register_exception_handlers
from backend.core.logging import configure_logging
from backend.database.connection import (
    initialize_database,
    mark_interrupted_work,
)
from backend.api.intelligence_routes import router as intelligence_router


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()

    configure_logging(settings.debug)

    settings.workspace_dir.mkdir(parents=True, exist_ok=True)

    initialize_database()
    mark_interrupted_work()

    logger.info("Backend started.")
    yield
    logger.info("Backend stopped.")


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        debug=settings.debug,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    app.include_router(repository_router)
    app.include_router(file_router)
    app.include_router(task_router)
    app.include_router(patch_router)
    app.include_router(intelligence_router)

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "healthy"}

    return app


app = create_app()