"""POST /chat, POST /predict, GET /symptoms (P5.13).

Chat is open to logged-out users (decision D8) and rate-limited per client IP and per
session. The message is passed to the pipeline and dropped: it is never written to Postgres,
Redis or the logs.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.deps import RedisDep, SettingsDep
from app.pipeline.orchestrator import Orchestrator, PipelineUnavailable
from app.pipeline.session import SessionStore
from app.rate_limit import client_ip, enforce
from app.routers.scheduling import nearest_doctors
from app.schemas import ChatIn, ChatResponse, PredictIn, SymptomList

router = APIRouter(tags=["chat"])


def _orchestrator(request: Request) -> Orchestrator:
    app = request.app
    comps = app.state.components
    store = SessionStore(app.state.redis, app.state.settings.session_ttl_seconds, len(comps.symptoms))

    async def find(specialty, lat, lng, limit):
        async with app.state.sessionmaker() as db:
            return await nearest_doctors(db, specialty, lat, lng, limit)

    return Orchestrator(comps, store, find)


def _unavailable(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                         f"The symptom checker is not available right now ({exc}). "
                         "Doctor search and booking still work.")


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatIn, request: Request, redis: RedisDep, settings: SettingsDep) -> dict:
    ip = client_ip(request)
    await enforce(redis, "chat-ip", ip, settings.chat_rate_limit, settings.chat_rate_window_seconds)
    if body.session_id:
        await enforce(redis, "chat-sess", body.session_id, settings.chat_rate_limit,
                      settings.chat_rate_window_seconds)
    orch = _orchestrator(request)
    fua = (body.follow_up_answer.symptom, body.follow_up_answer.answer) if body.follow_up_answer else None
    try:
        res = await orch.handle_chat(body.message, body.session_id, body.lat, body.lng, fua)
    except PipelineUnavailable as exc:
        raise _unavailable(exc) from None
    return res.as_dict()


@router.post("/predict", response_model=ChatResponse)
async def predict(body: PredictIn, request: Request, redis: RedisDep, settings: SettingsDep) -> dict:
    """Structured checker: canonical symptom names → stages 2–4 (skips extraction/matching)."""
    await enforce(redis, "chat-ip", client_ip(request), settings.chat_rate_limit,
                  settings.chat_rate_window_seconds)
    orch = _orchestrator(request)
    if not orch.c.symptoms:
        raise _unavailable(RuntimeError("vocabulary not loaded"))
    names = [s.strip().lower() for s in body.symptoms]
    unknown = [s for s in names if s not in orch.sym_index]
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"Unknown symptom names: {', '.join(unknown[:5])}. Use GET /symptoms.")
    try:
        res = await orch.predict(names, body.lat, body.lng)
    except PipelineUnavailable as exc:
        raise _unavailable(exc) from None
    return res.as_dict()


@router.get("/symptoms", response_model=SymptomList)
async def symptoms(request: Request, q: str | None = Query(None, max_length=60),
                   limit: int = Query(20, ge=1, le=377)) -> dict:
    """Autocomplete over the 377 canonical symptom names (prefix matches first)."""
    names: list[str] = request.app.state.components.symptoms
    if not q or not q.strip():
        return {"items": names[:limit]}
    t = " ".join(q.lower().split())
    starts = [n for n in names if n.startswith(t)]
    words = [n for n in names if n not in starts and any(w.startswith(t) for w in n.split())]
    contains = [n for n in names if t in n and n not in starts and n not in words]
    return {"items": (starts + words + contains)[:limit]}
