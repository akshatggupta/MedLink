"""Chat session memory in Redis (P5.12).

Stored per random session id, TTL SESSION_TTL_SECONDS (1800 s):
  - x bits (as the list of set indices into symptoms.json),
  - asked follow-up symptoms (canonical names, from our own vocabulary) and the pending one,
  - turn and follow-up counters.
Never the message text, never phrases, never predictions. Nothing here touches Postgres.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field

import numpy as np
from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger(__name__)
KEY_PREFIX = "chat:sess:"


@dataclass
class ChatSession:
    id: str
    x: np.ndarray  # (n_symptoms,) uint8
    asked: list[str] = field(default_factory=list)
    pending: str | None = None  # the symptom of the last follow-up question
    turns: int = 0
    followups: int = 0
    is_new: bool = True

    def to_json(self) -> str:
        return json.dumps(
            {
                "x": np.flatnonzero(self.x).astype(int).tolist(),
                "asked": self.asked,
                "pending": self.pending,
                "turns": self.turns,
                "followups": self.followups,
            }
        )


def _valid_id(session_id: str | None) -> str | None:
    if not session_id:
        return None
    try:
        return str(uuid.UUID(str(session_id)))
    except (ValueError, AttributeError, TypeError):
        return None


class SessionStore:
    def __init__(self, redis: Redis, ttl_seconds: int, n_symptoms: int) -> None:
        self.redis = redis
        self.ttl = ttl_seconds
        self.n = n_symptoms

    def new(self) -> ChatSession:
        return ChatSession(id=str(uuid.uuid4()), x=np.zeros(self.n, dtype=np.uint8))

    async def load(self, session_id: str | None) -> ChatSession:
        sid = _valid_id(session_id)
        if sid is None:
            return self.new()
        try:
            raw = await self.redis.get(KEY_PREFIX + sid)
        except RedisError:
            log.warning("session_redis_unavailable")
            raw = None
        if not raw:
            s = self.new()
            s.id = sid  # keep the client's id so the conversation continues under it
            return s
        try:
            d = json.loads(raw)
            x = np.zeros(self.n, dtype=np.uint8)
            idx = [int(i) for i in d.get("x", []) if 0 <= int(i) < self.n]
            x[idx] = 1
            return ChatSession(
                id=sid, x=x, asked=[str(a) for a in d.get("asked", [])][:50],
                pending=d.get("pending"), turns=int(d.get("turns", 0)),
                followups=int(d.get("followups", 0)), is_new=False,
            )
        except (ValueError, TypeError):
            log.warning("session_corrupt_reset")
            s = self.new()
            s.id = sid
            return s

    async def save(self, session: ChatSession) -> None:
        try:
            await self.redis.set(KEY_PREFIX + session.id, session.to_json(), ex=self.ttl)
        except RedisError:
            log.warning("session_redis_unavailable")
