"""Provider chain with timeouts and fallback (03-target-architecture.md §3).

``LLMRouter(primary, fallbacks)`` tries each provider in order. Every call is bounded by the
provider's own ``timeout`` attribute (seconds; ``default_timeout`` when absent). Exceptions never
escape: when all providers fail the router returns ``(None, "none")`` and the caller uses its
deterministic fallback (clause/n-gram extraction, template explanation).

``build_router`` builds the chain from settings: configured provider -> groq (when a key is set
and groq is not already primary). ``mock`` is used only when explicitly configured.
"""

from __future__ import annotations

import asyncio
import logging

from app.llm.base import LLMError, LLMProvider, UnavailableProvider

log = logging.getLogger(__name__)

PROVIDERS = ("biomedlm_remote", "biomedlm_local", "groq", "mock")


class LLMRouter:
    def __init__(
        self,
        primary: LLMProvider,
        fallbacks: list[LLMProvider] | None = None,
        default_timeout: float = 30.0,
    ) -> None:
        self.primary = primary
        self.fallbacks = list(fallbacks or [])
        self.default_timeout = default_timeout

    @property
    def chain(self) -> list[LLMProvider]:
        return [self.primary, *self.fallbacks]

    @property
    def names(self) -> list[str]:
        return [p.name for p in self.chain]

    @property
    def active(self) -> list[LLMProvider]:
        """Providers that are actually configured; unconfigured ones (no key / URL / GPU,
        ``available = False``) are skipped up front, so a router with none answers instantly."""
        return [p for p in self.chain if getattr(p, "available", True)]

    def _timeout(self, p: LLMProvider) -> float:
        t = getattr(p, "timeout", None)
        return float(t) if t else self.default_timeout

    async def _call(self, p: LLMProvider, coro_factory) -> object:
        return await asyncio.wait_for(coro_factory(p), timeout=self._timeout(p))

    async def extract(self, complaint: str) -> tuple[list[str] | None, str]:
        """Symptom phrases from the first provider that answers. ``[]`` is a valid answer
        (the message reports no symptoms); ``None`` means every provider failed."""
        for p in self.active:
            try:
                out = await self._call(p, lambda q: q.extract_symptom_phrases(complaint))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - nothing may escape (contract)
                log.warning("llm extract failed provider=%s err=%s", p.name, _describe(e))
                continue
            if isinstance(out, list) and all(isinstance(x, str) for x in out):
                return out, p.name
            log.warning("llm extract bad output provider=%s", p.name)
        return None, "none"

    async def explain(
        self, complaint: str, candidates: list[tuple[str, float]], passages: list[str]
    ) -> tuple[str | None, str]:
        """Explanation text from the first provider that answers with non-empty text."""
        for p in self.active:
            try:
                out = await self._call(p, lambda q: q.explain(complaint, candidates, passages))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("llm explain failed provider=%s err=%s", p.name, _describe(e))
                continue
            if isinstance(out, str) and out.strip():
                return out, p.name
            log.warning("llm explain empty output provider=%s", p.name)
        return None, "none"


def _describe(e: BaseException) -> str:
    # Never log message bodies or keys: type plus our own short messages only.
    if isinstance(e, LLMError):
        return str(e)
    if isinstance(e, TimeoutError):
        return "timeout"
    return type(e).__name__


def build_router(
    provider: str,
    groq_api_key: str | None,
    groq_model: str = "openai/gpt-oss-20b",
    biomedlm_url: str | None = None,
    biomedlm_token: str | None = None,
) -> LLMRouter:
    """Chain = configured provider -> groq (if a key is present and groq is not primary).

    A configured provider that cannot run (no key / URL / GPU) is replaced by an
    ``UnavailableProvider`` that fails fast, so the app still starts and falls back.
    """
    provider = (provider or "").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError(f"LLM_PROVIDER must be one of {PROVIDERS}, got {provider!r}")

    def groq() -> LLMProvider:
        from app.llm.groq import GroqProvider

        if not groq_api_key:
            return UnavailableProvider("groq", "GROQ_API_KEY not set")
        return GroqProvider(groq_api_key, groq_model)

    primary: LLMProvider
    if provider == "mock":
        from app.llm.mock import MockProvider

        primary = MockProvider()
    elif provider == "groq":
        primary = groq()
    elif provider == "biomedlm_remote":
        if not biomedlm_url:
            primary = UnavailableProvider("biomedlm_remote", "BIOMEDLM_URL not set")
        else:
            from app.llm.biomedlm_remote import BioMedLMRemoteProvider

            try:
                primary = BioMedLMRemoteProvider(biomedlm_url, biomedlm_token)
            except ValueError as e:
                primary = UnavailableProvider("biomedlm_remote", str(e))
    else:  # biomedlm_local
        from app.llm.biomedlm_local import make_local_provider

        primary = make_local_provider()

    fallbacks: list[LLMProvider] = []
    if provider != "groq" and groq_api_key:
        fallbacks.append(groq())
    if isinstance(primary, UnavailableProvider):
        log.warning("LLM provider %s unavailable: %s", primary.name, primary.reason)
    return LLMRouter(primary, fallbacks)
