"""P5.10 readiness, P5.16 metrics (bounded labels, no identifiers)."""

import re


async def test_healthz_and_readyz(client, seeded):
    assert (await client.get("/healthz")).json() == {"status": "ok"}
    r = await client.get("/api/v1/readyz")
    assert r.status_code == 200, r.text
    comps = r.json()["components"]
    for k in ("database", "redis", "red_flags", "matcher", "classifier", "retriever",
              "specialty_table", "llm", "followup", "vocabulary"):
        assert comps[k]["ready"] is True, k


async def test_metrics_exposed_without_identifiers(client, seeded):
    await client.post("/api/v1/chat", json={"message": "I have a cough and a headache"})
    await client.post("/api/v1/chat", json={"message": "chest pain"})
    body = (await client.get("/metrics")).text
    for name in ("medlink_pipeline_stage_seconds", "medlink_chat_status_total",
                 "medlink_llm_provider_total", "medlink_llm_fallback_total", "medlink_urgency_total",
                 "medlink_bookings_total", "http_request"):
        assert name in body, name
    assert 'medlink_pipeline_stage_seconds_count{stage="classify"}' in body
    assert 'medlink_urgency_total{level="emergency"}' in body
    # no uuids, e-mails or symptom words in any label value
    labels = " ".join(re.findall(r"\{[^}]*\}", body))
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", labels)
    assert "@" not in labels and "headache" not in labels and "cough" not in labels


async def test_redis_down_is_degraded_not_fatal(test_settings, db_engine, components, seeded):
    """Fault isolation: without Redis, readiness stays green, chat is single-turn, doctor
    search and the rest of the API keep working."""
    from redis.asyncio import from_url

    from app.main import create_app
    from tests.helpers import new_client

    dead = from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2, socket_timeout=0.2)
    app = create_app(test_settings, components=components, redis=dead)
    async with app.router.lifespan_context(app):
        async with new_client(app) as c:
            r = await c.get("/readyz")
            assert r.status_code == 200, r.text
            assert r.json()["components"]["redis"]["ready"] is False
            assert "degraded" in r.json()["components"]["redis"]["detail"]
            assert (await c.get("/api/v1/doctors")).status_code == 200
            chat = await c.post("/api/v1/chat", json={"message": "I have a cough"})
            assert chat.status_code == 200 and chat.json()["predictions"]
            login = await c.post("/api/v1/auth/login", json={
                "email": "patient.demo@example.com", "password": "patient-pass-123"})
            assert login.status_code == 200
    await dead.aclose()


async def test_llm_counters_share_one_unit(app, client, seeded):
    """provider_total and fallback_total both count explanation requests (alert ratio)."""
    from prometheus_client import REGISTRY

    from tests.fakes import FakeRouter

    def val(name, labels=None):
        return REGISTRY.get_sample_value(name, labels or {}) or 0.0

    def providers():
        return sum(val("medlink_llm_provider_total", {"provider": p})
                   for p in ("mock", "template", "groq", "biomedlm_remote", "biomedlm_local"))

    p0, f0 = providers(), val("medlink_llm_fallback_total")
    app.state.components.llm = FakeRouter(explain_text=None)  # every explain falls back
    for _ in range(3):
        await client.post("/api/v1/chat", json={"message": "I have a cough and a headache"})
    assert providers() - p0 == 3
    assert val("medlink_llm_fallback_total") - f0 == 3
    app.state.components.llm = FakeRouter()
    await client.post("/api/v1/chat", json={"message": "I have a cough and a headache"})
    assert providers() - p0 == 4 and val("medlink_llm_fallback_total") - f0 == 3
