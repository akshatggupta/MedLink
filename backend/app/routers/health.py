"""Liveness and readiness (P5.10).

/readyz fails (503) only when the database or a core pipeline artefact (vocabulary, red-flag
rules, matcher, classifier, specialty table) is missing. Redis, the retriever, the LLM and the
follow-up table are reported but not fatal.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    app = request.app
    comps = app.state.components.status()
    try:
        async with app.state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        comps["database"] = {"ready": True, "required": True, "detail": "ok"}
    except Exception as exc:  # noqa: BLE001
        comps["database"] = {"ready": False, "required": True, "detail": type(exc).__name__}
    try:
        await app.state.redis.ping()
        comps["redis"] = {"ready": True, "required": False, "detail": "ok"}
    except Exception as exc:  # noqa: BLE001
        # Not fatal (fault isolation, P8.8): chat becomes single-turn, rate limits fail open,
        # the doctor-list cache is skipped; doctor search and booking keep working.
        comps["redis"] = {"ready": False, "required": False,
                          "detail": f"degraded ({type(exc).__name__}): chat is single-turn"}
    ready = all(c["ready"] for c in comps.values() if c["required"])
    return JSONResponse(
        {"status": "ready" if ready else "not_ready", "components": comps},
        status_code=200 if ready else 503,
    )
