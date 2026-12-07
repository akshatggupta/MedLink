"""BioMedLM inference server for a GPU host (P4b.11). UNTESTED ON A GPU in this repo's dev env.

Loads BioMedLM in 4-bit NF4 with float16 compute plus the QLoRA adapter, tries to merge the
adapter into the 4-bit weights and falls back to serving base + adapter unmerged when the merge
fails or changes the output (see ``BioMedLMEngine`` in ``backend/app/llm/biomedlm_local.py``;
the Docker image copies ``backend/app`` so this server and the backend share one implementation
of prompt building, the 1024-token budget and decoding).

Endpoints (wire format = ``backend/app/llm/biomedlm_remote.py``):
  GET  /healthz   no auth   -> {"status", "model": {...merge info...}}
  POST /extract   bearer    {"complaint"} -> {"phrases": [...]}
  POST /explain   bearer    {"complaint", "candidates": [{"disease","probability"}], "passages"}
                            -> {"text", "trimmed"}
Decoding: greedy, repetition_penalty 1.1, no_repeat_ngram_size 3, stop at EOS or "###";
max_new_tokens 60 (extract) and 110 (explain; the prompt budget reserves exactly that, 07 §4).

Environment: BIOMEDLM_TOKEN (required), BIOMEDLM_BASE (default stanford-crfm/BioMedLM),
BIOMEDLM_ADAPTER_DIR (default /models/biomedlm_lora), BIOMEDLM_MERGE (1/0, default 1),
BIOMEDLM_EXPLAIN_MAX_NEW_TOKENS (default 110). Run: uvicorn server:app --host 0.0.0.0 --port 8001
Licence (R3): research/evaluation use only; do not expose publicly without the owner's go-ahead.
"""

from __future__ import annotations

import asyncio
import hmac
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

# backend/app is importable as "app": in the image it sits next to this file; in the repo it is
# ../../backend.
_HERE = Path(__file__).resolve().parent
for cand in (_HERE, _HERE.parents[1] / "backend"):
    if (cand / "app" / "llm").is_dir():
        sys.path.insert(0, str(cand))
        break

from app.llm.base import LLMError

MAX_COMPLAINT = 4000
MAX_PASSAGE = 4000


class ExtractIn(BaseModel):
    complaint: str = Field(min_length=1, max_length=MAX_COMPLAINT)


class ExtractOut(BaseModel):
    phrases: list[str]


class Candidate(BaseModel):
    disease: str = Field(min_length=1, max_length=200)
    probability: float = Field(ge=0.0, le=1.0)


class ExplainIn(BaseModel):
    complaint: str = Field(min_length=1, max_length=MAX_COMPLAINT)
    candidates: list[Candidate] = Field(max_length=10)
    passages: list[str] = Field(max_length=5)


class ExplainOut(BaseModel):
    text: str
    trimmed: bool


def make_engine() -> Any:  # pragma: no cover - GPU only
    from app.llm.biomedlm_local import BASE_MODEL, BioMedLMEngine

    return BioMedLMEngine(
        os.environ.get("BIOMEDLM_BASE", BASE_MODEL),
        os.environ.get("BIOMEDLM_ADAPTER_DIR", "/models/biomedlm_lora") or None,
        merge=os.environ.get("BIOMEDLM_MERGE", "1") != "0",
        explain_max_new=int(os.environ.get("BIOMEDLM_EXPLAIN_MAX_NEW_TOKENS", "110")),
    )


def create_app(
    engine: Any = None, token: str | None = None, load_on_startup: bool = True
) -> FastAPI:
    token = token if token is not None else os.environ.get("BIOMEDLM_TOKEN", "")
    if not token:
        raise RuntimeError(
            "BIOMEDLM_TOKEN must be set (bearer token for /extract and /explain)"
        )
    state: dict[str, Any] = {"engine": engine}
    gpu = asyncio.Semaphore(1)  # one generation at a time on a single T4

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if state["engine"] is None:
            state["engine"] = make_engine()
        if load_on_startup and hasattr(state["engine"], "load"):
            await asyncio.to_thread(state["engine"].load)
        yield

    app = FastAPI(
        title="MedLink BioMedLM inference",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def auth(authorization: str | None = Header(default=None)) -> None:
        scheme, _, given = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            given.encode(), token.encode()
        ):
            raise HTTPException(
                status_code=401,
                detail="unauthorized",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @app.get("/healthz")
    async def healthz() -> dict:
        eng = state["engine"]
        info = eng.info() if hasattr(eng, "info") else {}
        return {
            "status": "ok" if info.get("loaded", True) else "loading",
            "model": info,
        }

    @app.post("/extract", response_model=ExtractOut, dependencies=[Depends(auth)])
    async def extract(body: ExtractIn) -> ExtractOut:
        async with gpu:
            try:
                phrases = await asyncio.to_thread(
                    state["engine"].extract, body.complaint
                )
            except LLMError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
        return ExtractOut(phrases=phrases)

    @app.post("/explain", response_model=ExplainOut, dependencies=[Depends(auth)])
    async def explain(body: ExplainIn) -> ExplainOut:
        cands = [(c.disease, c.probability) for c in body.candidates]
        passages = [p[:MAX_PASSAGE] for p in body.passages]
        async with gpu:
            try:
                text = await asyncio.to_thread(
                    state["engine"].explain, body.complaint, cands, passages
                )
            except LLMError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
        return ExplainOut(text=str(text), trimmed=bool(getattr(text, "trimmed", False)))

    return app


if os.environ.get("BIOMEDLM_TOKEN"):  # module-level app for "uvicorn server:app"
    app = create_app()
