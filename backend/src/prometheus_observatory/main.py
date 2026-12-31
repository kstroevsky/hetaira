from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from . import (
    api_lab,
    api_profiles,
    api_psych,
    api_tone,
    models,  # noqa: F401
)
from .api import router
from .codebooks import register_codebooks
from .config import get_settings
from .database import Base, SessionLocal, assert_postgres_migration_current, engine
from .mcp_observatory.embeddings import stop_embedding_jobs
from .person_profiles import multiplex as multiplex_engine
from .portrait_warm_up import portrait_warm_up
from .read_cache import shutdown_l2_writer
from .seed import seed_demo


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if engine.dialect.name == "sqlite" and get_settings().allow_sqlite_create_all:
        Base.metadata.create_all(engine)
    else:
        assert_postgres_migration_current(engine)
    with SessionLocal() as session:
        register_codebooks(session)
        if get_settings().seed_demo:
            seed_demo(session)
    portrait_warm_up.schedule_all(engine)
    try:
        yield
    finally:
        # Stop the warm-up first: its finished result still has to reach the L2 writer.
        portrait_warm_up.stop(timeout=5.0)
        stop_embedding_jobs(timeout=5.0)
        shutdown_l2_writer(timeout=2.0)


def _bind_multiplex_http_runner() -> None:
    """Expose the live multiplex builder under the names the profiles router probes."""
    if any(
        callable(getattr(multiplex_engine, name, None))
        for name in ("run_multiplex", "run_multiplex_graph", "compute_multiplex")
    ):
        return
    builder = getattr(multiplex_engine, "build_multiplex", None)
    if callable(builder):
        multiplex_engine.run_multiplex = builder


def create_app() -> FastAPI:
    _bind_multiplex_http_runner()
    current = get_settings()
    application = FastAPI(
        title="Prometheus Observatory API",
        version="0.1.0",
        description="Evidence-first, Russian-first computational conversation observatory.",
        lifespan=lifespan,
    )
    application.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=4)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=current.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(router)
    application.include_router(api_tone.router)
    application.include_router(api_profiles.router)
    application.include_router(api_psych.router)
    application.include_router(api_lab.router)
    return application


settings = get_settings()
app = create_app()
