"""P5.12: Redis session holds bits, asked symptoms and counters only; TTL 1800 s."""

import json
import uuid

import fakeredis
import numpy as np

from app.pipeline.session import KEY_PREFIX, SessionStore


async def test_roundtrip_and_ttl():
    r = fakeredis.aioredis.FakeRedis()
    store = SessionStore(r, 1800, 377)
    s = await store.load(None)
    assert s.is_new and uuid.UUID(s.id)
    s.x[[3, 10]] = 1
    s.asked.append("nausea")
    s.pending = "nausea"
    s.turns = 2
    await store.save(s)
    raw = json.loads(await r.get(KEY_PREFIX + s.id))
    assert set(raw) == {"x", "asked", "pending", "turns", "followups"}
    assert raw["x"] == [3, 10]
    ttl = await r.ttl(KEY_PREFIX + s.id)
    assert 1790 <= ttl <= 1800
    s2 = await store.load(s.id)
    assert not s2.is_new
    assert np.flatnonzero(s2.x).tolist() == [3, 10]
    assert s2.asked == ["nausea"] and s2.pending == "nausea" and s2.turns == 2


async def test_invalid_or_unknown_ids():
    r = fakeredis.aioredis.FakeRedis()
    store = SessionStore(r, 1800, 377)
    s = await store.load("not-a-uuid; DROP TABLE")
    assert s.is_new and s.id != "not-a-uuid; DROP TABLE"
    sid = str(uuid.uuid4())
    s = await store.load(sid)  # expired / unknown -> fresh session under the same id
    assert s.is_new and s.id == sid and s.x.sum() == 0


async def test_corrupt_payload_resets():
    r = fakeredis.aioredis.FakeRedis()
    store = SessionStore(r, 1800, 377)
    sid = str(uuid.uuid4())
    await r.set(KEY_PREFIX + sid, "{not json")
    s = await store.load(sid)
    assert s.x.sum() == 0
