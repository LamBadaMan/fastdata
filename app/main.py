"""fastdata server.

Run in the VM next to the Terminal:
    uvicorn app.main:app --host 0.0.0.0 --port 8000
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app.api import errors, warnings
from app.api.routers.bloomberg import router as bloomberg
from app.api.routers.gie import router as gie
from app.api.routers.health import router as health
from app.bloomberg import BloombergConnectionError, BQuery
from app.gie.service import GieService
from app.settings import get_settings

logger = logging.getLogger("fastdata")


def _setup_logging() -> None:
    # The warnings collector also sits on this logger; look for a console handler specifically.
    if not any(type(h) is logging.StreamHandler for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)-9s %(name)s - %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _setup_logging()
    settings = get_settings()
    app.state.settings = settings
    app.state.session = None
    app.state.bquery = None
    app.state.bloomberg_unavailable = None

    try:
        from app.bloomberg.session import BloombergSession
    except ImportError as exc:
        app.state.bloomberg_unavailable = f"blpapi is not installed on this server ({exc})."
        logger.warning(app.state.bloomberg_unavailable)
    else:
        session = BloombergSession(
            settings.blp_host, settings.blp_port, settings.blp_timeout_ms, settings.record_dir
        )
        app.state.session = session
        app.state.bquery = BQuery(session, bql_app_name=settings.bql_app_name)
        try:
            await run_in_threadpool(session.start)
        except BloombergConnectionError as exc:
            logger.warning("%s Will try again on the first request.", exc)

    app.state.gie = GieService.from_key(settings.gie_key) if settings.gie_key else None
    if app.state.gie is None:
        logger.warning("GIE_KEY is not set; the GIE endpoints will answer 503.")

    yield

    if app.state.session is not None:
        await run_in_threadpool(app.state.session.stop)


app = FastAPI(
    title="fastdata",
    description=(
        "Bloomberg and GIE data as tables. Send `Accept: application/vnd.apache.arrow.stream` "
        "to get Arrow instead of JSON."
    ),
    version="2.0.0",
    docs_url="/",
    lifespan=lifespan,
)

errors.install(app)
warnings.install()

app.include_router(health)
app.include_router(bloomberg)
app.include_router(gie)
