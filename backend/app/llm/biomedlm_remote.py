"""BioMedLM served by ``ml/inference_server`` on a GPU host (P4b.12).

HTTPS + bearer token, 15 s timeout, no retry (the router falls back to Groq, then the template).
The paper's chatbot "is accessed via an encrypted API, not an open connection" (§III), so plain
``http://`` is refused unless the host is loopback or a single-label name on a private Docker
network (e.g. ``http://llm:8001`` inside ``deploy/docker-compose.gpu.yml``).

Wire format (kept in step with ``ml/inference_server/server.py``):
  POST /extract  {"complaint": str}                                   -> {"phrases": [str]}
  POST /explain  {"complaint": str, "candidates": [{"disease", "probability"}],
                  "passages": [str]}                                   -> {"text": str, "trimmed": bool}
The server builds the 1024-token prompt itself with BioMedLM's real tokenizer, using
``app.pipeline.generator.build_biomedlm_prompt`` (same code, copied into its image).
"""

from __future__ import annotations

from urllib.parse import urlparse

import httpx

from app.llm.base import MAX_PHRASES, LLMError, LLMText, parse_phrase_list

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _check_url(url: str) -> str:
    u = urlparse(url)
    if u.scheme not in {"http", "https"} or not u.hostname:
        raise ValueError(f"BIOMEDLM_URL must be an http(s) URL, got {url!r}")
    if u.scheme == "http" and u.hostname not in _LOCAL_HOSTS and "." in u.hostname:
        raise ValueError("BIOMEDLM_URL must use https:// (plain http only for loopback/compose)")
    return url.rstrip("/")


class BioMedLMRemoteProvider:
    name = "biomedlm_remote"

    def __init__(
        self,
        url: str,
        token: str | None,
        *,
        request_timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = _check_url(url)
        self._token = token or ""
        self.request_timeout = request_timeout
        self.timeout = request_timeout + 1.0
        self._transport = transport

    def __repr__(self) -> str:
        return f"BioMedLMRemoteProvider(url={self.url!r})"

    async def _post(self, path: str, payload: dict) -> dict:
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        try:
            async with httpx.AsyncClient(
                timeout=self.request_timeout, transport=self._transport
            ) as client:
                r = await client.post(f"{self.url}{path}", json=payload, headers=headers)
        except httpx.HTTPError as e:
            raise LLMError(f"biomedlm_remote transport error: {type(e).__name__}") from e
        if r.status_code != 200:
            raise LLMError(f"biomedlm_remote HTTP {r.status_code}")
        try:
            data = r.json()
        except ValueError as e:
            raise LLMError("biomedlm_remote: response is not JSON") from e
        if not isinstance(data, dict):
            raise LLMError("biomedlm_remote: unexpected response")
        return data

    async def extract_symptom_phrases(self, complaint: str) -> list[str]:
        data = await self._post("/extract", {"complaint": complaint})
        phrases = data.get("phrases")
        if not isinstance(phrases, list) or not all(isinstance(p, str) for p in phrases):
            raise LLMError("biomedlm_remote: bad /extract payload")
        # Re-run the shared parser so cleaning rules are identical to the other providers.
        return parse_phrase_list("; ".join(phrases))[:MAX_PHRASES]

    async def explain(
        self, complaint: str, candidates: list[tuple[str, float]], passages: list[str]
    ) -> str:
        payload = {
            "complaint": complaint,
            "candidates": [{"disease": d, "probability": float(p)} for d, p in candidates],
            "passages": list(passages),
        }
        data = await self._post("/explain", payload)
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            raise LLMError("biomedlm_remote: empty explanation")
        return LLMText(text.strip(), trimmed=bool(data.get("trimmed", False)))
