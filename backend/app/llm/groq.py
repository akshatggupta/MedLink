"""Groq hosted model - the paper's "released prototype" LLM (Table III) (P4a.3).

``openai/gpt-oss-20b``, temperature 0.3, 200 completion tokens, 20 s timeout, one retry.

Notes checked against the Groq docs on 2026-12-07 (console.groq.com/docs/api-reference and
/docs/reasoning):
- ``max_tokens`` is deprecated in favour of ``max_completion_tokens``; we send the latter (200).
- gpt-oss models are reasoning models: reasoning goes to ``message.reasoning`` and the final answer
  to ``message.content``. Only ``content`` is ever read. Reasoning tokens count against the
  completion budget, so we request ``reasoning_effort="low"`` (gpt-oss accepts low/medium/high;
  default medium) and ``include_reasoning=false``. If the budget is still used up before any
  final content appears, ``content`` is empty and that is treated as a failure (router falls back).
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from app.llm.base import (
    EXPLAIN_SYSTEM_PROMPT,
    EXTRACT_SYSTEM_PROMPT,
    LLMError,
    explain_user_message,
    parse_phrase_lines,
)

log = logging.getLogger(__name__)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-20b"
_RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class GroqProvider:
    name = "groq"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        *,
        temperature: float = 0.3,
        max_tokens: int = 200,
        request_timeout: float = 20.0,
        retries: int = 1,
        reasoning_effort: str | None = "low",
        url: str = GROQ_URL,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_backoff: float = 0.5,
    ) -> None:
        if not api_key:
            raise ValueError("GroqProvider needs an API key")
        self._key = api_key
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.request_timeout = request_timeout
        self.retries = retries
        self.reasoning_effort = reasoning_effort
        self.url = url
        self._transport = transport
        self.retry_backoff = retry_backoff
        # Deadline the router enforces around one call: every attempt plus backoff.
        self.timeout = request_timeout * (retries + 1) + retry_backoff * retries + 1.0

    def __repr__(self) -> str:  # never print the key
        return f"GroqProvider(model={self.model!r})"

    async def _chat(self, system: str, user: str) -> str:
        body: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self.temperature,
            "max_completion_tokens": self.max_tokens,
        }
        if self.reasoning_effort and "gpt-oss" in self.model:
            body["reasoning_effort"] = self.reasoning_effort
            body["include_reasoning"] = False
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}

        last: Exception | None = None
        async with httpx.AsyncClient(
            timeout=self.request_timeout, transport=self._transport
        ) as client:
            for attempt in range(self.retries + 1):
                if attempt:
                    await asyncio.sleep(self.retry_backoff)
                try:
                    r = await client.post(self.url, json=body, headers=headers)
                except httpx.HTTPError as e:  # timeouts, connection errors
                    last = LLMError(f"groq transport error: {type(e).__name__}")
                    continue
                if r.status_code in _RETRYABLE_STATUS:
                    last = LLMError(f"groq HTTP {r.status_code}")
                    continue
                if r.status_code != 200:
                    raise LLMError(f"groq HTTP {r.status_code}")
                return self._content(r)
        raise last or LLMError("groq failed")

    @staticmethod
    def _content(r: httpx.Response) -> str:
        try:
            choice = r.json()["choices"][0]
            content = choice["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
            raise LLMError("groq: malformed response") from e
        content = content.strip()
        if not content:
            reason = choice.get("finish_reason")
            raise LLMError(f"groq: empty final content (finish_reason={reason})")
        return content

    async def extract_symptom_phrases(self, complaint: str) -> list[str]:
        return parse_phrase_lines(await self._chat(EXTRACT_SYSTEM_PROMPT, complaint.strip()))

    async def explain(
        self, complaint: str, candidates: list[tuple[str, float]], passages: list[str]
    ) -> str:
        return await self._chat(
            EXPLAIN_SYSTEM_PROMPT, explain_user_message(complaint, candidates, passages)
        )
