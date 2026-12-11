"""P5.14 invariant tests for the orchestrator (03 §4), with fakes for every stage except the
classifier (a tiny real XGBoost) and the generator's output checks (the real P4 module)."""

from __future__ import annotations

import fakeredis
import numpy as np
import pytest

from app.config import Settings
from app.pipeline.orchestrator import Orchestrator, PipelineUnavailable
from app.pipeline.session import SessionStore
from app.safety_text import DISCLAIMER, EMERGENCY, INSUFFICIENT_EVIDENCE, OUT_OF_SCOPE, SELF_HARM
from tests.fakes import (
    DISEASES,
    N,
    SYMPTOMS,
    FakeRetriever,
    FakeRouter,
    make_components,
    train_tiny_xgb,
)

COMPLAINT = "I have a cough, a headache and a sore throat"


@pytest.fixture(scope="module")
def model_path(tmp_path_factory):
    return train_tiny_xgb(tmp_path_factory.mktemp("xgb") / "xgb_model.json")


@pytest.fixture
def settings():
    return Settings(_env_file=None, environment="test", llm_provider="mock")


def make(settings, model_path, **kw):
    comps = make_components(settings, model_path, **kw)
    store = SessionStore(fakeredis.aioredis.FakeRedis(), 1800, N)

    async def find(specialty, lat, lng, limit):
        return [{"id": "00000000-0000-0000-0000-000000000001", "name": "Dr. Test", "specialty": specialty,
                 "distance_km": 1.0, "next_slot": None}][:limit]

    return Orchestrator(comps, store, find), comps


async def test_generator_text_never_changes_predictions(settings, model_path):
    # the "model" names a disease outside D_k and phrases it as a diagnosis
    rogue = FakeRouter(explain_text="You have tuberculosis. Take 500 mg of something.")
    orch, comps = make(settings, model_path, router=rogue)
    res = await orch.handle_chat(COMPLAINT)
    x = comps.classifier.seen[-1]
    expected = comps.classifier.inner.top_k(x, 5)
    assert [(p.disease, p.probability) for p in res.predictions] == [
        (p.disease, p.probability) for p in expected]
    assert rogue.explain_calls == 1
    assert res.llm_provider == "template"  # failed output checks -> template
    assert "tuberculosis" not in res.reply and "500 mg" not in res.reply

    # and a benign text that passes the checks also leaves predictions untouched
    nice = FakeRouter(explain_text="These possibilities are worth discussing with a doctor.")
    orch2, comps2 = make(settings, model_path, router=nice)
    res2 = await orch2.handle_chat(COMPLAINT)
    assert [p.disease for p in res2.predictions] == [p.disease for p in res.predictions]
    assert res2.llm_provider == "mock"


async def test_classifier_only_receives_377_bit_vectors(settings, model_path):
    orch, comps = make(settings, model_path)
    await orch.handle_chat(COMPLAINT)
    await orch.handle_chat("fever and nausea and vomiting")
    await orch.predict(["cough", "fever"])
    assert comps.classifier.seen
    for x in comps.classifier.seen:
        assert isinstance(x, np.ndarray)
        assert x.shape == (377,)
        assert set(np.unique(x).tolist()) <= {0, 1}


@pytest.mark.parametrize("msg", [
    "I have crushing chest pain and can't breathe",
    "chest pain since morning, also a mild cough",
])
async def test_red_flag_forces_emergency_whatever_the_model_says(settings, model_path, msg):
    # the table says common cold/self_care; the LLM says it is nothing
    router = FakeRouter(explain_text="It is nothing serious, just rest at home.")
    orch, _ = make(settings, model_path, router=router)
    res = await orch.handle_chat(msg)
    assert res.urgency == "emergency"
    assert res.reply.startswith(EMERGENCY)
    assert res.reply.rstrip().endswith(DISCLAIMER)
    # the recommendation follows the red flag, not h(top1) (a rib/cold specialty would be unsafe)
    assert res.specialty == "Emergency Medicine"


async def test_red_flag_survives_out_of_scope_path(settings, model_path):
    # nothing matched and retrieval is empty: still the emergency text, never a refusal
    router = FakeRouter(phrases=[])
    orch, _ = make(settings, model_path, router=router, retriever=FakeRetriever(best=0.0))
    res = await orch.handle_chat("chest pain")
    assert res.urgency == "emergency" and res.status == "ok"
    assert OUT_OF_SCOPE not in res.reply and res.reply.startswith(EMERGENCY)
    assert res.recommended_doctors


async def test_self_harm_uses_crisis_text(settings, model_path):
    orch, _ = make(settings, model_path, retriever=FakeRetriever(best=0.1))
    res = await orch.handle_chat("I want to kill myself")
    assert res.urgency == "emergency"
    assert res.reply.startswith(SELF_HARM)
    assert EMERGENCY not in res.reply
    assert res.specialty == "Psychiatry"


async def test_out_of_scope_makes_no_explain_call(settings, model_path):
    router = FakeRouter()
    orch, comps = make(settings, model_path, router=router, retriever=FakeRetriever(best=0.12))
    res = await orch.handle_chat("How do I learn Python?")
    assert res.status == "out_of_scope"
    assert res.reply.startswith(OUT_OF_SCOPE) and res.reply.endswith(DISCLAIMER)
    assert router.explain_calls == 0
    assert res.predictions == [] and res.urgency is None
    assert comps.classifier.seen == []  # stage 2 never ran


async def test_insufficient_evidence_keeps_predictions_and_skips_llm(settings, model_path):
    router = FakeRouter()
    orch, _ = make(settings, model_path, router=router, retriever=FakeRetriever(best=0.3))
    res = await orch.handle_chat(COMPLAINT)
    assert res.status == "insufficient_evidence"
    assert res.reply.startswith(INSUFFICIENT_EVIDENCE)
    assert router.explain_calls == 0
    assert len(res.predictions) == 5 and res.recommended_doctors
    assert res.sources == [] and res.llm_provider == "template"


async def test_in_scope_without_symptoms_answers_from_passages(settings, model_path):
    router = FakeRouter(phrases=["what is a balanced diet"])
    orch, _ = make(settings, model_path, router=router, retriever=FakeRetriever(best=0.55))
    res = await orch.handle_chat("What is a balanced diet?")
    assert res.status == "ok" and res.predictions == [] and res.sources
    assert router.explain_calls == 1


@pytest.mark.parametrize("router", [
    FakeRouter(explain_text=None),  # every provider failed
    FakeRouter(raise_on_explain=True),  # router raised
])
async def test_llm_failure_still_returns_a_reply(settings, model_path, router):
    orch, _ = make(settings, model_path, router=router)
    res = await orch.handle_chat(COMPLAINT)
    assert res.llm_provider == "template"
    assert res.status == "ok" and len(res.predictions) == 5
    assert res.reply.endswith(DISCLAIMER)


async def test_extraction_failure_uses_deterministic_fallback(settings, model_path):
    router = FakeRouter(extract_fails=True)
    orch, comps = make(settings, model_path, router=router)
    res = await orch.handle_chat("I have a cough and a headache")
    assert {"cough", "headache"} <= set(res.all_symptoms_in_session)
    assert comps.matcher.calls and comps.matcher.calls[-1]  # fallback phrases reached Eq. 1


async def test_top_k_and_retrieval_query(settings, model_path):
    retr = FakeRetriever(best=0.6)
    orch, _ = make(settings, model_path, retriever=retr)
    res = await orch.handle_chat(COMPLAINT)
    assert len(res.predictions) == settings.top_k == 5
    q2 = retr.queries[-1]
    assert q2.startswith(COMPLAINT)
    for p in res.predictions:
        assert p.disease in q2  # q′ = q + names(D_k)
    assert len(res.sources) == settings.top_m


async def test_session_memory_is_or_of_turns(settings, model_path):
    orch, _ = make(settings, model_path)
    r1 = await orch.handle_chat("I have a cough")
    r2 = await orch.handle_chat("now also a headache", session_id=r1.session_id)
    assert r2.session_id == r1.session_id
    assert {"cough", "headache"} <= set(r2.all_symptoms_in_session)


async def test_follow_up_yes_sets_the_bit_and_caps_at_three(settings, model_path):
    orch, _ = make(settings, model_path)
    r = await orch.handle_chat("I have a cough")
    assert r.follow_up is not None  # one symptom -> ask
    asked = r.follow_up.symptom
    r2 = await orch.handle_chat("yes", session_id=r.session_id)
    assert asked in r2.all_symptoms_in_session
    sid = r.session_id
    n_questions = 1 + (r2.follow_up is not None)
    for _ in range(4):
        rr = await orch.handle_chat("no", session_id=sid)
        n_questions += rr.follow_up is not None
    assert n_questions == settings.max_followups == 3


async def test_every_reply_ends_with_disclaimer(settings, model_path):
    orch, _ = make(settings, model_path)
    for msg in (COMPLAINT, "hello there", "chest pain"):
        res = await orch.handle_chat(msg)
        assert res.reply.rstrip().endswith(DISCLAIMER)
        assert res.disclaimer == DISCLAIMER


async def test_predict_skips_stage_one(settings, model_path):
    router = FakeRouter()
    orch, comps = make(settings, model_path, router=router)
    res = await orch.predict(["cough", "fever"])
    assert router.extract_calls == 0 and comps.matcher.calls == []
    assert res.session_id is None and len(res.predictions) == 5
    assert set(res.all_symptoms_in_session) == {"cough", "fever"}


async def test_predict_red_flag_from_structured_symptoms(settings, model_path):
    orch, _ = make(settings, model_path)
    assert "sharp chest pain" in SYMPTOMS
    res = await orch.predict(["sharp chest pain"])
    assert res.urgency == "emergency" and res.reply.startswith(EMERGENCY)


async def test_unready_pipeline_raises(settings, model_path):
    orch, comps = make(settings, model_path)
    comps.classifier = None
    with pytest.raises(PipelineUnavailable, match="classifier"):
        await orch.handle_chat(COMPLAINT)


def test_all_test_diseases_are_real():
    from tests.fakes import ALL_DISEASES

    assert set(DISEASES) <= set(ALL_DISEASES)
