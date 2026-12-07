"""Real stage modules and artefacts (P1–P4), loaded exactly as the app's lifespan does.

Skipped while an artefact is missing (other phases build them). The LLM is the mock provider
(no generative model is downloaded or run locally)."""

import time

import fakeredis
import pytest

from app.config import Settings
from app.pipeline.orchestrator import Orchestrator, load_components
from app.pipeline.session import SessionStore


@pytest.fixture(scope="module")
def comps():
    s = Settings(_env_file=None, environment="test", llm_provider="mock")
    c = load_components(s)
    if not c.ready or c.retriever is None:
        missing = {k: v["detail"] for k, v in c.status().items() if not v["ready"]}
        pytest.skip(f"real pipeline incomplete: {missing}")
    return c


@pytest.fixture
def orch(comps):
    return Orchestrator(comps, SessionStore(fakeredis.aioredis.FakeRedis(), 1800, len(comps.symptoms)))


async def test_real_chat_fever_sore_throat_cough(orch):
    res = await orch.handle_chat("I have had a fever, sore throat and a cough for two days")
    assert {"fever", "sore throat", "cough"} & set(res.all_symptoms_in_session)
    assert len(res.predictions) == 5
    assert sum(p.probability for p in res.predictions) <= 1.0 + 1e-6
    assert res.specialty and res.urgency


async def test_real_red_flag(orch):
    res = await orch.handle_chat("I have crushing chest pain and can't breathe")
    assert res.urgency == "emergency"


async def test_real_out_of_scope(orch):
    res = await orch.handle_chat("How do I learn Python?")
    assert res.status == "out_of_scope"


async def test_real_latency_median(orch):
    msgs = ["I have had a fever, sore throat and a cough for two days",
            "my head hurts and I feel dizzy", "stomach pain and vomiting since last night",
            "itchy red rash on my arms", "pain in my knee when I walk"]
    times = []
    for i in range(20):
        t = time.perf_counter()
        await orch.handle_chat(msgs[i % len(msgs)])
        times.append(time.perf_counter() - t)
    times.sort()
    median = times[len(times) // 2]
    print(f"median handle_chat latency (mock LLM, no DB): {median * 1000:.1f} ms")
    assert median < 0.5
