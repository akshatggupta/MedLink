"""Fixed-window rate limiter on Redis (login P5.5, chat P5.13).

Keys are hashed so Redis holds no raw IPs or e-mail addresses. If Redis is unreachable the
limiter fails open (logs a warning) — availability of auth/booking beats a strict limit.
"""

from __future__ import annotations

import hashlib
import logging

from fastapi import HTTPException, Request, status
from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger(__name__)


def _key(scope: str, ident: str) -> str:
    return f"rl:{scope}:{hashlib.sha256(ident.encode()).hexdigest()[:32]}"


async def hit(redis: Redis, scope: str, ident: str, limit: int, window_s: int) -> tuple[bool, int]:
    """Count one hit. Returns (allowed, retry_after_seconds)."""
    key = _key(scope, ident)
    try:
        async with redis.pipeline(transaction=True) as p:
            p.incr(key)
            p.expire(key, window_s, nx=True)
            p.ttl(key)
            count, _, ttl = await p.execute()
    except RedisError:
        log.warning("rate_limit_redis_unavailable", extra={"scope": scope})
        return True, 0
    if int(count) > limit:
        return False, max(int(ttl), 1)
    return True, 0


async def reset(redis: Redis, scope: str, ident: str) -> None:
    try:
        await redis.delete(_key(scope, ident))
    except RedisError:
        pass


def client_ip(request: Request) -> str:
    # Uvicorn's proxy-headers handling already resolves X-Forwarded-For from trusted proxies
    # (FORWARDED_ALLOW_IPS) into request.client; reading the raw header here would let a client
    # spoof it and dodge the limit.
    return request.client.host if request.client else "unknown"


async def enforce(redis: Redis, scope: str, ident: str, limit: int, window_s: int) -> None:
    allowed, retry = await hit(redis, scope, ident, limit, window_s)
    if not allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests, please wait and try again.",
            headers={"Retry-After": str(retry)},
        )
