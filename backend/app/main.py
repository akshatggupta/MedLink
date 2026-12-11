"""MedLink API — app factory, routers, CORS, metrics, lifespan (P5.1, P5.10).

Run from ``backend/``:  uvicorn app.main:app
The lifespan loads every pipeline artefact once. A missing artefact does not stop the app:
/readyz reports it (and returns 503), /chat answers 503 with the reason, and auth, doctors and
appointments keep working — fault isolation between layers, as the paper requires. In prod
(ENVIRONMENT=prod) missing secrets are a startup error.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from starlette.responses import Response

from app.config import Settings, get_settings
from app.crypto import FieldCipher, set_cipher
from app.db import make_engine, make_sessionmaker
from app.logging_conf import configure_logging
from app.pipeline.orchestrator import Components, load_components
from app.routers import admin, appointments, auth, chat, doctor_portal, doctors, health, me
from app.security import JWTCodec

log = logging.getLogger("app")

TAGS = [
    {"name": "auth", "description": "Register (consent required), login, refresh, logout — httpOnly cookies"},
    {"name": "me", "description": "Current user, DPDP export and erasure"},
    {"name": "doctors", "description": "Specialties, doctor search with distance, open slots"},
    {"name": "appointments", "description": "Patient bookings (409 when a slot is taken)"},
    {"name": "doctor", "description": "Doctor dashboard: own appointments and weekly schedule"},
    {"name": "chat", "description": "The four-stage triage pipeline (Fig. 3); no chat text is stored"},
    {"name": "admin", "description": "Verify self-registered doctors"},
    {"name": "health", "description": "Liveness, readiness, metrics"},
]


def _instrument(app: FastAPI) -> None:
    """Default HTTP metrics (request count/latency by route template — no IDs in labels)."""
    from prometheus_fastapi_instrumentator import Instrumentator

    global _INSTRUMENTATOR
    if _INSTRUMENTATOR is None:  # metrics live in the global registry: create them once
        _INSTRUMENTATOR = Instrumentator(
            should_group_status_codes=True, should_ignore_untemplated=True,
            excluded_handlers=["/metrics", "/api/v1/metrics", "/healthz", "/api/v1/healthz"],
        )
        before = list(app.user_middleware)
        # bucket edges around 11 s so the HighChatLatency alert (deploy/prometheus/alerts.yml) can fire
        _INSTRUMENTATOR.instrument(app, latency_lowr_buckets=(0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 11, 15, 20, 30, 60))
        # Remember the middleware entry instrument() added so later apps (tests build many)
        # reuse it instead of registering the same Prometheus metrics twice.
        _INSTRUMENTATOR_MIDDLEWARE[:] = [m for m in app.user_middleware if m not in before]
    else:
        _INSTRUMENTATOR.app = app
        for entry in reversed(_INSTRUMENTATOR_MIDDLEWARE):
            app.user_middleware.insert(0, entry)


_INSTRUMENTATOR: Any = None
_INSTRUMENTATOR_MIDDLEWARE: list = []


def create_app(
    settings: Settings | None = None,
    *,
    components: Components | None = None,
    redis: Any = None,
    engine: Any = None,
) -> FastAPI:
    """Build the app. Tests inject fakes (components, fakeredis, a test engine)."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging()
        app.state.settings = settings
        app.state.jwt = JWTCodec(settings)
        set_cipher(FieldCipher(settings.field_encryption_key,
                               allow_ephemeral=settings.environment != "prod"))
        app.state.engine = engine or make_engine(settings.database_url)
        app.state.sessionmaker = make_sessionmaker(app.state.engine)
        if redis is not None:
            app.state.redis = redis
        elif settings.redis_url.startswith("memory://"):
            # Single-process local mode (scripts/run-local.sh on a machine without Redis):
            # an in-process store keeps session bits, follow-ups and rate limits working.
            # Not for multi-replica deployments — each process would have its own memory.
            if settings.environment == "prod":
                raise RuntimeError("REDIS_URL=memory:// is for local single-process use only")
            import fakeredis

            app.state.redis = fakeredis.aioredis.FakeRedis()
        else:
            from redis.asyncio import from_url

            app.state.redis = from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=2)
        if components is not None:
            app.state.components = components
        else:
            app.state.components = await asyncio.to_thread(load_components, settings)
        st = app.state.components.status()
        missing = {k: v["detail"] for k, v in st.items() if not v["ready"]}
        if missing:
            log.warning("pipeline_degraded", extra={"missing": ", ".join(sorted(missing))})
            if settings.environment == "prod" and not app.state.components.ready:
                log.error("pipeline_not_ready_in_prod")
        log.info("startup_complete", extra={"pipeline_ready": app.state.components.ready})
        yield
        if engine is None:
            await app.state.engine.dispose()
        if redis is None:
            await app.state.redis.aclose()

    app = FastAPI(
        title="MedLink API",
        version="0.1.0",
        description=(
            "Triage-support research prototype (not a medical device). Free text → symptoms "
            "(Eq. 1) → XGBoost top-k (Eq. 2) → retrieved evidence → explanation, specialty "
            "(Eq. 3), urgency, doctors and booking. All endpoints under /api/v1."
        ),
        openapi_tags=TAGS,
        lifespan=lifespan,
    )
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        if settings.secure_cookies:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):  # no bodies, no tracebacks in logs
        log.error("unhandled_error", extra={"exc_type": type(exc).__name__, "path": request.url.path})
        return JSONResponse({"detail": "Internal server error"}, status_code=500)

    p = settings.api_prefix
    for r in (auth.router, me.router, doctors.router, appointments.router, doctor_portal.router,
              chat.router, admin.router, health.router):
        app.include_router(r, prefix=p)
    app.include_router(health.router)  # /healthz, /readyz at the root too (probes)

    def metrics_endpoint() -> Response:
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)

    app.add_api_route("/metrics", metrics_endpoint, methods=["GET"], tags=["health"],
                      include_in_schema=False)
    app.add_api_route(f"{p}/metrics", metrics_endpoint, methods=["GET"], tags=["health"],
                      summary="Prometheus metrics")
    _instrument(app)
    return app


app = create_app()
