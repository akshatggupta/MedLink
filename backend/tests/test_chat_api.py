"""P5.12 / P5.13: /chat, /predict, /symptoms; message text never stored or logged."""

import io
import logging

from sqlalchemy import text

from app.logging_conf import JsonFormatter, RedactFilter
from tests.conftest import TABLES

MARKER = "zqxjv-unique-marker"


async def test_chat_contract(client, seeded):
    r = await client.post("/api/v1/chat", json={
        "message": "I have had a fever, sore throat and a cough for two days",
        "lat": 28.6862, "lng": 77.4462})
    assert r.status_code == 200, r.text
    b = r.json()
    for k in ("session_id", "status", "reply", "llm_provider", "symptoms", "all_symptoms_in_session",
              "predictions", "specialty", "urgency", "follow_up", "sources", "recommended_doctors",
              "disclaimer"):
        assert k in b
    assert b["status"] == "ok" and len(b["predictions"]) == 5
    assert sum(p["probability"] for p in b["predictions"]) <= 1.0 + 1e-6
    assert {"fever", "cough"} <= set(b["all_symptoms_in_session"])
    assert b["specialty"] and b["urgency"] and b["sources"]
    docs = b["recommended_doctors"]
    assert 1 <= len(docs) <= 3 and all(d["specialty"] == b["specialty"] for d in docs)
    assert all(d["distance_km"] is not None and d["next_slot"] for d in docs)
    assert b["reply"].endswith(b["disclaimer"])


async def test_message_text_is_never_stored_or_logged(client, seeded, db_engine, redis):
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(JsonFormatter())
    h.addFilter(RedactFilter())
    root = logging.getLogger()
    root.addHandler(h)
    old = root.level
    root.setLevel(logging.DEBUG)
    try:
        msg = f"I have a cough and a headache {MARKER}"
        r = await client.post("/api/v1/chat", json={"message": msg})
        assert r.status_code == 200
        sid = r.json()["session_id"]
        await client.post("/api/v1/chat", json={"message": f"yes {MARKER}", "session_id": sid})
    finally:
        root.removeHandler(h)
        root.setLevel(old)
    # 1) no table holds the text (whole-row JSON dump of every table)
    async with db_engine.connect() as conn:
        tables = (await conn.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"))).scalars().all()
        assert "chat" not in " ".join(tables)
        for t in tables:
            dump = (await conn.execute(text(f"SELECT coalesce(string_agg(row_to_json(x)::text, ' '), '') "
                                            f"FROM {t} x"))).scalar()
            assert MARKER not in dump, t
            # seeded doctor bios mention "headache", so look for the user's phrase, not the bare word
            assert "cough and a headache" not in dump, t
    assert set(TABLES) | {"alembic_version"} >= set(tables)
    # 2) Redis holds bits and counters only
    for key in await redis.keys("*"):
        val = await redis.get(key) if (await redis.type(key)) == b"string" else b""
        assert MARKER.encode() not in key + (val or b"")
        assert b"headache" not in (val or b"")
    # 3) logs carry no message text or symptoms
    assert MARKER not in buf.getvalue() and "headache" not in buf.getvalue()


async def test_chat_validation_and_limits(client, seeded):
    assert (await client.post("/api/v1/chat", json={"message": ""})).status_code == 422
    assert (await client.post("/api/v1/chat", json={"message": "a" * 1001})).status_code == 422


async def test_chat_rate_limited(app, seeded):
    from tests.helpers import new_client

    app.state.settings.chat_rate_limit = 3
    try:
        async with new_client(app) as c:
            codes = [(await c.post("/api/v1/chat", json={"message": "cough"})).status_code
                     for _ in range(4)]
    finally:
        app.state.settings.chat_rate_limit = 1000
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


async def test_chat_session_continues(client, seeded):
    r1 = (await client.post("/api/v1/chat", json={"message": "I have a cough"})).json()
    r2 = (await client.post("/api/v1/chat", json={"message": "and a headache",
                                                   "session_id": r1["session_id"]})).json()
    assert r2["session_id"] == r1["session_id"]
    assert {"cough", "headache"} <= set(r2["all_symptoms_in_session"])


async def test_out_of_scope_via_api(app, seeded):
    from tests.fakes import FakeRetriever
    from tests.helpers import new_client

    app.state.components.retriever = FakeRetriever(best=0.1)
    async with new_client(app) as c:
        b = (await c.post("/api/v1/chat", json={"message": "Draw me a box"})).json()
    assert b["status"] == "out_of_scope" and b["predictions"] == [] and b["recommended_doctors"] == []


async def test_predict(client, seeded):
    r = await client.post("/api/v1/predict", json={"symptoms": ["cough", "fever", "headache"]})
    assert r.status_code == 200
    b = r.json()
    assert len(b["predictions"]) == 5 and b["session_id"] is None
    bad = await client.post("/api/v1/predict", json={"symptoms": ["not a symptom"]})
    assert bad.status_code == 422
    em = (await client.post("/api/v1/predict", json={"symptoms": ["sharp chest pain"]})).json()
    assert em["urgency"] == "emergency"


async def test_symptom_autocomplete(client, seeded):
    items = (await client.get("/api/v1/symptoms", params={"q": "head"})).json()["items"]
    assert items and items[0].startswith("head") and "headache" in items
    allx = (await client.get("/api/v1/symptoms", params={"limit": 377})).json()["items"]
    assert len(allx) == 377


async def test_chat_503_when_pipeline_missing_but_rest_works(app, seeded):
    from tests.helpers import new_client

    app.state.components.classifier = None
    async with new_client(app) as c:
        r = await c.post("/api/v1/chat", json={"message": "cough"})
        assert r.status_code == 503 and "classifier" in r.json()["detail"]
        assert (await c.get("/api/v1/doctors")).status_code == 200
        ready = await c.get("/readyz")
        assert ready.status_code == 503
        assert ready.json()["components"]["classifier"]["ready"] is False
