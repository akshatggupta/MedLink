"""REDIS_URL=memory:// — the in-process store used by scripts/run-local.sh when no Redis exists."""

import fakeredis
import pytest

from app.main import create_app


async def test_memory_url_uses_in_process_store(test_settings, db_engine, components):
    s = test_settings.model_copy(update={"redis_url": "memory://"})
    application = create_app(s, components=components)
    async with application.router.lifespan_context(application):
        r = application.state.redis
        assert isinstance(r, fakeredis.aioredis.FakeRedis)
        await r.set("k", "v")
        assert await r.get("k") == b"v"  # sessions, follow-ups and rate limits can persist


async def test_memory_url_refused_in_prod(test_settings, db_engine, components):
    s = test_settings.model_copy(update={"redis_url": "memory://", "environment": "prod"})
    application = create_app(s, components=components)
    with pytest.raises(RuntimeError, match="memory://"):
        async with application.router.lifespan_context(application):
            pass
