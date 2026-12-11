import asyncio

import pytest

from app.llm.base import UnavailableProvider
from app.llm.mock import MockProvider
from app.llm.router import LLMRouter, build_router


async def test_primary_answers():
    r = LLMRouter(MockProvider("a", explain_text="A"), [MockProvider("b", explain_text="B")])
    assert await r.explain("q", [], []) == ("A", "a")
    phrases, who = await r.extract("headache, fever")
    assert phrases == ["headache", "fever"] and who == "a"


async def test_fallback_on_error_timeout_and_empty():
    slow = MockProvider("slow", delay=1.0, timeout=0.05)
    err = MockProvider("err", fail=RuntimeError("boom"))
    empty = MockProvider("empty", explain_text="   ")
    good = MockProvider("good", explain_text="G")
    r = LLMRouter(slow, [err, empty, good])
    assert await r.explain("q", [], []) == ("G", "good")


async def test_all_fail_returns_none_and_never_raises():
    r = LLMRouter(MockProvider("a", fail=True), [MockProvider("b", fail=ValueError("x"))])
    assert await r.explain("q", [], []) == (None, "none")
    assert await r.extract("q") == (None, "none")


async def test_empty_extraction_is_a_valid_answer():
    r = LLMRouter(MockProvider("a", extract_result=[]), [MockProvider("b")])
    assert await r.extract("hello") == ([], "a")


async def test_bad_extract_output_falls_through():
    class Bad(MockProvider):
        async def extract_symptom_phrases(self, complaint):
            return "not a list"

    r = LLMRouter(Bad("bad"), [MockProvider("b")])
    assert (await r.extract("fever"))[1] == "b"


async def test_timeout_uses_provider_attribute():
    r = LLMRouter(MockProvider("slow", delay=0.5, timeout=0.01), [])
    t0 = asyncio.get_running_loop().time()
    assert await r.explain("q", [], []) == (None, "none")
    assert asyncio.get_running_loop().time() - t0 < 0.4


def test_build_router_chains():
    r = build_router("mock", None)
    assert r.names == ["mock"]
    r = build_router("mock", "k")
    assert r.names == ["mock", "groq"]
    r = build_router("groq", "k")
    assert r.names == ["groq"]
    r = build_router("groq", None)
    assert r.names == ["groq"] and isinstance(r.primary, UnavailableProvider)
    r = build_router(
        "biomedlm_remote", "k", biomedlm_url="https://gpu.example.org", biomedlm_token="t"
    )
    assert r.names == ["biomedlm_remote", "groq"]
    r = build_router("biomedlm_remote", None)
    assert isinstance(r.primary, UnavailableProvider)
    r = build_router("biomedlm_remote", None, biomedlm_url="http://public.example.org")
    assert isinstance(r.primary, UnavailableProvider)
    r = build_router("biomedlm_local", "k")
    assert r.names == ["biomedlm_local", "groq"]  # no CUDA here -> fail-fast stand-in
    with pytest.raises(ValueError):
        build_router("gpt4", None)


async def test_unconfigured_groq_falls_back_to_none():
    r = build_router("groq", None)
    assert await r.explain("q", [("flu", 0.5)], []) == (None, "none")


async def test_unconfigured_providers_are_skipped_up_front():
    class Spy(UnavailableProvider):
        async def explain(self, *a):
            raise AssertionError("must not be called")

        async def extract_symptom_phrases(self, *a):
            raise AssertionError("must not be called")

    r = LLMRouter(Spy("groq", "no key"), [MockProvider("b", explain_text="B")])
    assert r.active[0].name == "b"
    assert await r.explain("q", [], []) == ("B", "b")
    r = LLMRouter(Spy("groq", "no key"), [])
    assert await r.explain("q", [], []) == (None, "none")
    assert await r.extract("q") == (None, "none")
