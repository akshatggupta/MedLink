"""Settings from the environment (03-target-architecture.md §7).

Every variable of §7 is here. The four pipeline settings default to the paper's values
(τ = 0.70, k = 5, m = 3, cut-off 0.40); ``tests/test_config.py`` pins them.
Paths default to the repository layout so ``uvicorn app.main:app`` works from ``backend/``;
in Docker they are overridden (ARTIFACTS_DIR=/app/artifacts, CHROMA_DIR=/app/chroma,
TABLES_DIR=/app/tables).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ARTIFACTS_DIR = REPO_ROOT / "ml" / "artifacts"
DEFAULT_TABLES_DIR = REPO_ROOT / "ml" / "data" / "tables"


class Settings(BaseSettings):
    # ---- runtime ----
    environment: Literal["dev", "test", "prod"] = "dev"
    api_prefix: str = "/api/v1"

    # ---- data stores ----
    database_url: str = "postgresql+asyncpg://medlink:medlink@localhost:5432/medlink"
    redis_url: str = "redis://localhost:6379/0"

    # ---- secrets (empty by default; dev generates ephemeral ones, prod refuses to start) ----
    jwt_secret: str = ""
    field_encryption_key: str = ""

    # ---- web ----
    cors_origins: str = "http://localhost:3000"
    backend_url: str = "http://localhost:8000"

    # ---- LLM ----
    llm_provider: Literal["biomedlm_remote", "biomedlm_local", "groq", "mock"] = "groq"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"
    biomedlm_url: str = ""
    biomedlm_token: str = ""

    # ---- artefacts ----
    artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR
    # Classifier file inside artifacts_dir. Empty = xgb_model_tuned.json when it exists (the variant
    # with the lower validation loss, see ml/reports/table_iv.md), otherwise xgb_model.json.
    xgb_model_file: str = ""
    chroma_dir: Path | None = None  # default: ARTIFACTS_DIR/chroma
    tables_dir: Path = DEFAULT_TABLES_DIR
    chroma_collection: str = "medlink_kb"

    # ---- pipeline (paper values) ----
    tau: float = 0.70
    top_k: int = 5
    top_m: int = 3
    rag_min_sim: float = 0.40
    session_ttl_seconds: int = 1800
    max_followups: int = 3
    message_max_chars: int = 1000

    # ---- auth ----
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    consent_version: str = "2026-12-v1"
    login_rate_limit: int = 10  # attempts per window per IP+email
    login_rate_window_seconds: int = 300
    chat_rate_limit: int = 30  # requests per window per IP
    chat_rate_window_seconds: int = 60
    doctor_list_cache_seconds: int = 60
    cookie_secure: bool | None = None  # None = auto (Secure unless backend_url is localhost)

    # ---- tooling ----
    hf_home: str = ""
    pip_cache_dir: str = ""

    model_config = SettingsConfigDict(
        # the repo-root .env (located from this file, not the working folder) is always read;
        # a .env in the working folder is read last and wins
        env_file=(Path(__file__).resolve().parents[2] / ".env", ".env"), extra="ignore", case_sensitive=False, populate_by_name=True
    )

    @model_validator(mode="after")
    def _derive(self) -> Settings:
        if self.chroma_dir is None:
            self.chroma_dir = self.artifacts_dir / "chroma"
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        host = self.backend_url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
        return host not in {"localhost", "127.0.0.1", "0.0.0.0", "api", "testserver"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
