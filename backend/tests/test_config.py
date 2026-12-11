"""P5.1 / P5.14: settings come from the environment; the paper's pipeline values are pinned."""

from pathlib import Path

from app.config import REPO_ROOT, Settings

PIPELINE_VARS = ("TAU", "TOP_K", "TOP_M", "RAG_MIN_SIM", "ARTIFACTS_DIR", "CHROMA_DIR",
                 "TABLES_DIR", "SESSION_TTL_SECONDS")


def _clean(monkeypatch):
    for v in PIPELINE_VARS:
        monkeypatch.delenv(v, raising=False)


def test_paper_defaults_are_pinned(monkeypatch):
    _clean(monkeypatch)
    s = Settings(_env_file=None)
    assert s.tau == 0.70  # Eq. 1
    assert s.top_k == 5  # |D_k|
    assert s.top_m == 3  # |R_m|
    assert s.rag_min_sim == 0.40  # §III-D cut-off
    assert s.session_ttl_seconds == 1800


def test_default_paths_follow_the_repo(monkeypatch):
    _clean(monkeypatch)
    s = Settings(_env_file=None)
    assert s.artifacts_dir == REPO_ROOT / "ml" / "artifacts"
    assert s.chroma_dir == s.artifacts_dir / "chroma"
    assert s.tables_dir == REPO_ROOT / "ml" / "data" / "tables"
    assert (s.artifacts_dir / "symptoms.json").exists()


def test_env_overrides(monkeypatch):
    _clean(monkeypatch)
    monkeypatch.setenv("TAU", "0.8")
    monkeypatch.setenv("ARTIFACTS_DIR", "/app/artifacts")
    monkeypatch.setenv("TABLES_DIR", "/app/tables")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    s = Settings(_env_file=None)
    assert s.tau == 0.8
    assert s.chroma_dir == Path("/app/artifacts/chroma")
    assert s.tables_dir == Path("/app/tables")
    assert s.llm_provider == "mock"


def test_every_section7_variable_is_a_setting():
    names = {"database_url", "redis_url", "jwt_secret", "field_encryption_key", "cors_origins",
             "llm_provider", "groq_api_key", "groq_model", "biomedlm_url", "biomedlm_token",
             "artifacts_dir", "chroma_dir", "tau", "top_k", "top_m", "rag_min_sim",
             "session_ttl_seconds", "backend_url", "hf_home", "pip_cache_dir"}
    assert names <= set(Settings.model_fields)


def test_secure_cookie_auto():
    assert Settings(_env_file=None, backend_url="http://localhost:8000").secure_cookies is False
    assert Settings(_env_file=None, backend_url="https://medlink.example.org").secure_cookies is True
