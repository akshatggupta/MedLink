"""No LLM anywhere (owner's machine): LLM_PROVIDER=groq and no GROQ_API_KEY.

The app must still answer /chat end to end — deterministic extraction (fallback_phrases),
Eq. 1, XGBoost, retrieval and the template explanation — with llm_provider "template",
quickly, and /readyz must stay green (template mode is reported, not failed)."""

import time

from app.config import Settings
from app.pipeline.orchestrator import build_llm
from app.safety_text import DISCLAIMER


def test_build_llm_without_key_is_template_mode():
    s = Settings(_env_file=None, llm_provider="groq", groq_api_key="")
    router, detail = build_llm(s)
    assert router is None
    assert detail.startswith("none (template mode)") and "GROQ_API_KEY" in detail


def test_mock_provider_is_a_real_router():
    router, detail = build_llm(Settings(_env_file=None, llm_provider="mock"))
    assert router is not None and "mock" in detail


async def test_chat_end_to_end_in_template_mode(app, client, seeded):
    s = Settings(_env_file=None, llm_provider="groq", groq_api_key="")
    comps = app.state.components
    comps.llm, comps.llm_detail = build_llm(s)
    assert comps.llm is None

    t = time.perf_counter()
    r = await client.post("/api/v1/chat", json={
        "message": "I have had a fever, sore throat and a cough for two days"})
    elapsed = time.perf_counter() - t
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "ok" and b["llm_provider"] == "template"
    assert len(b["predictions"]) == 5 and b["specialty"]
    assert {"fever", "cough"} <= set(b["all_symptoms_in_session"])  # via fallback_phrases
    assert b["reply"].endswith(DISCLAIMER) and "possibilities" in b["reply"]
    assert elapsed < 2.0

    ready = await client.get("/readyz")
    assert ready.status_code == 200
    llm = ready.json()["components"]["llm"]
    assert llm["required"] is False and llm["mode"] == "template"
    assert llm["detail"].startswith("none (template mode)")

    metrics = (await client.get("/metrics")).text
    assert 'medlink_llm_provider_total{provider="template"}' in metrics
