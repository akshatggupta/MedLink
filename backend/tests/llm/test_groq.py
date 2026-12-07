import json

import httpx
import pytest

from app.llm.base import DISCLAIMER, LLMError
from app.llm.groq import GROQ_URL, GroqProvider


def _resp(content, reasoning="thinking...", finish="stop"):
    return {
        "choices": [
            {
                "index": 0,
                "finish_reason": finish,
                "message": {"role": "assistant", "content": content, "reasoning": reasoning},
            }
        ]
    }


def make(handler, **kw):
    return GroqProvider("test-key", transport=httpx.MockTransport(handler), retry_backoff=0, **kw)


async def test_request_shape_and_extract_parsing():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=_resp("- headache\n- fever\n"))

    out = await make(handler).extract_symptom_phrases("my head hurts and I am hot")
    assert out == ["headache", "fever"]
    b = seen["body"]
    assert seen["url"] == GROQ_URL and seen["auth"] == "Bearer test-key"
    assert b["model"] == "openai/gpt-oss-20b"
    assert b["temperature"] == 0.3 and b["max_completion_tokens"] == 200
    assert b["reasoning_effort"] == "low" and b["include_reasoning"] is False
    assert "Do not name diseases" in b["messages"][0]["content"]


async def test_explain_reads_final_content_not_reasoning():
    def handler(req):
        body = json.loads(req.content)
        user = body["messages"][1]["content"]
        assert "migraine (0.40)" in user and "[1] Passage one." in user
        assert DISCLAIMER in body["messages"][0]["content"]
        return httpx.Response(200, json=_resp("Final answer.", reasoning="secret chain"))

    out = await make(handler).explain("headache", [("migraine", 0.4)], ["Passage one."])
    assert out == "Final answer."


async def test_one_retry_then_success():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503, json={})
        return httpx.Response(200, json=_resp("ok text"))

    assert await make(handler).explain("x", [], []) == "ok text"
    assert len(calls) == 2


async def test_gives_up_after_one_retry():
    calls = []

    def handler(req):
        calls.append(1)
        raise httpx.ReadTimeout("slow", request=req)

    with pytest.raises(LLMError):
        await make(handler).explain("x", [], [])
    assert len(calls) == 2


async def test_non_retryable_status_and_empty_content():
    with pytest.raises(LLMError):
        await make(lambda r: httpx.Response(401, json={})).explain("x", [], [])
    empty = lambda r: httpx.Response(200, json=_resp("", finish="length"))
    with pytest.raises(LLMError, match="length"):
        await make(empty).explain("x", [], [])
    with pytest.raises(LLMError):
        await make(lambda r: httpx.Response(200, text="nope")).explain("x", [], [])


def test_key_never_in_repr_and_required():
    assert "test-key" not in repr(GroqProvider("test-key"))
    with pytest.raises(ValueError):
        GroqProvider("")


def test_timeouts():
    p = GroqProvider("k")
    assert p.request_timeout == 20.0 and p.retries == 1
    assert p.timeout > 40.0  # router deadline covers both attempts


@pytest.mark.integration
async def test_live_groq_five_samples():
    import os

    key = os.environ.get("GROQ_API_KEY")
    if not key:
        pytest.skip("GROQ_API_KEY not set")
    p = GroqProvider(key)
    for s in [
        "I have a headache and fever",
        "my chest hurts when I breathe",
        "itchy red rash",
        "stomach pain and diarrhoea since yesterday",
        "I feel tired and dizzy",
    ]:
        assert await p.extract_symptom_phrases(s)
        assert (await p.explain(s, [("migraine", 0.4)], ["Migraine is a headache."])).strip()
