"""CPU tests for the inference server's HTTP layer with a fake engine (no model, no GPU)."""

import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app.llm.base import LLMText
from server import create_app


class FakeEngine:
    loaded = False

    def load(self):
        self.loaded = True

    def info(self):
        return {"loaded": self.loaded, "merged": False, "merge_note": "fake"}

    def extract(self, complaint):
        return ["headache", "fever"]

    def explain(self, complaint, candidates, passages):
        assert candidates == [("migraine", 0.4)] and passages == ["p1", "p2", "p3"]
        return LLMText("Possibly migraine.", trimmed=True)


@pytest.fixture
def client():
    with TestClient(create_app(FakeEngine(), token="s3cret")) as c:
        yield c


H = {"Authorization": "Bearer s3cret"}


def test_healthz_no_auth(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json()["model"]["loaded"] is True


def test_auth_required(client):
    assert client.post("/extract", json={"complaint": "x"}).status_code == 401
    bad = {"Authorization": "Bearer nope"}
    assert (
        client.post("/extract", json={"complaint": "x"}, headers=bad).status_code == 401
    )
    assert (
        client.post(
            "/extract", json={"complaint": "x"}, headers={"Authorization": "s3cret"}
        ).status_code
        == 401
    )


def test_extract_and_explain(client):
    r = client.post("/extract", json={"complaint": "head hurts"}, headers=H)
    assert r.json() == {"phrases": ["headache", "fever"]}
    r = client.post(
        "/explain",
        headers=H,
        json={
            "complaint": "head hurts",
            "candidates": [{"disease": "migraine", "probability": 0.4}],
            "passages": ["p1", "p2", "p3"],
        },
    )
    assert r.json() == {"text": "Possibly migraine.", "trimmed": True}


def test_validation(client):
    assert client.post("/extract", json={"complaint": ""}, headers=H).status_code == 422
    r = client.post(
        "/explain",
        headers=H,
        json={
            "complaint": "x",
            "candidates": [{"disease": "m", "probability": 2}],
            "passages": [],
        },
    )
    assert r.status_code == 422


def test_token_required():
    with pytest.raises(RuntimeError):
        create_app(FakeEngine(), token="")
