import json

import httpx
import pytest

from app.llm.base import LLMError
from app.llm.biomedlm_remote import BioMedLMRemoteProvider


def make(handler, url="https://gpu.example.org"):
    return BioMedLMRemoteProvider(url, "tok", transport=httpx.MockTransport(handler))


async def test_extract_and_explain_wire_format():
    def handler(req):
        assert req.headers["authorization"] == "Bearer tok"
        body = json.loads(req.content)
        if req.url.path == "/extract":
            assert body == {"complaint": "head hurts"}
            return httpx.Response(200, json={"phrases": ["headache", " fever ", ""]})
        assert req.url.path == "/explain"
        assert body["candidates"] == [{"disease": "migraine", "probability": 0.4}]
        assert body["passages"] == ["p1"]
        return httpx.Response(200, json={"text": "Some text.", "trimmed": True})

    p = make(handler)
    assert await p.extract_symptom_phrases("head hurts") == ["headache", "fever"]
    out = await p.explain("head hurts", [("migraine", 0.4)], ["p1"])
    assert out == "Some text." and out.trimmed is True


async def test_errors_become_llm_error():
    with pytest.raises(LLMError):
        await make(lambda r: httpx.Response(401)).explain("x", [], [])
    with pytest.raises(LLMError):
        await make(lambda r: httpx.Response(200, json={"text": ""})).explain("x", [], [])
    with pytest.raises(LLMError):
        await make(lambda r: httpx.Response(200, json={"phrases": "x"})).extract_symptom_phrases(
            "x"
        )

    def boom(r):
        raise httpx.ConnectError("down", request=r)

    with pytest.raises(LLMError):
        await make(boom).extract_symptom_phrases("x")


def test_url_policy_and_timeout():
    with pytest.raises(ValueError):
        BioMedLMRemoteProvider("http://gpu.example.org", "t")
    BioMedLMRemoteProvider("http://localhost:8001", "t")
    BioMedLMRemoteProvider("http://llm:8001", "t")  # compose-internal service name
    p = BioMedLMRemoteProvider("https://gpu.example.org/", "t")
    assert p.url == "https://gpu.example.org" and p.request_timeout == 15.0
