from app.llm.base import LLMText
from app.llm.biomedlm_local import BioMedLMLocalProvider, make_local_provider, postprocess
from app.llm.router import LLMRouter


def test_postprocess_stops_at_marker_and_eos():
    assert postprocess(" headache; fever<|endoftext|>junk") == "headache; fever"
    assert postprocess(" Text here.\n### Task: explain\n...") == "Text here."
    assert postprocess(" a ## b") == "a"


class FakeEngine:
    def extract(self, complaint):
        return ["headache"]

    def explain(self, complaint, candidates, passages):
        return LLMText("Possible migraine.", trimmed=True)


async def test_local_provider_wraps_engine_in_thread():
    r = LLMRouter(BioMedLMLocalProvider(FakeEngine()), [])
    assert await r.extract("x") == (["headache"], "biomedlm_local")
    text, who = await r.explain("x", [("migraine", 0.5)], ["p"])
    assert who == "biomedlm_local" and text.trimmed is True


def test_make_local_provider_without_cuda_is_unavailable():
    p = make_local_provider()
    assert p.name == "biomedlm_local"
    assert hasattr(p, "reason")  # UnavailableProvider on a CPU-only machine
