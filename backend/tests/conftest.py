"""Shared fixtures.

Postgres: the ``pgserver`` package (embedded PostgreSQL binaries) — one server per test session,
migrated with ``alembic upgrade head``; tables are truncated before each DB test.
The brief asks for the data dir under the repo's git-ignored ``.pgdata/``; PostgreSQL refuses a
data directory whose permissions are not 0700, which a Windows-drive (drvfs/9p) mount cannot
provide, so when ``chmod 700`` does not stick there the fixture falls back to
``~/.cache/medlink/pgdata`` (Linux filesystem). Override with MEDLINK_TEST_PGDATA.

Redis: ``fakeredis``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import fakeredis
import pytest
from cryptography.fernet import Fernet

from app.config import REPO_ROOT, Settings

BACKEND = Path(__file__).resolve().parents[1]
TEST_DB = "medlink_test"
TABLES = ("audit_log", "appointments", "doctor_schedules", "doctors", "specialties", "users")


REPO_PGDATA = REPO_ROOT / ".pgdata" / "pg"
FALLBACK_PGDATA = Path.home() / ".cache" / "medlink" / "pgdata"


def _perms_stick(parent: Path) -> bool:
    try:
        parent.mkdir(parents=True, exist_ok=True)
        probe = parent / "permprobe"
        probe.mkdir(exist_ok=True)
        os.chmod(probe, 0o700)
        ok = (probe.stat().st_mode & 0o777) == 0o700
        probe.rmdir()
        return ok
    except OSError:
        return False


def _start(pgserver, datadir: Path):
    datadir.parent.mkdir(parents=True, exist_ok=True)
    return pgserver.get_server(str(datadir), cleanup_mode="stop")  # stopped at interpreter exit


def asyncpg_url(srv, database: str) -> str:
    """pgserver gives postgresql://postgres:@/postgres?host=<socket dir>; swap driver and db."""
    uri = srv.get_uri(database)
    return uri.replace("postgresql://", "postgresql+asyncpg://", 1)


def _server(pgserver):
    """Repo's .pgdata/ first (brief); fall back to the Linux filesystem if PostgreSQL rejects
    the drvfs directory (it requires 0700 permissions)."""
    env = os.environ.get("MEDLINK_TEST_PGDATA")
    if env:
        return _start(pgserver, Path(env)), Path(env)
    if _perms_stick(REPO_PGDATA.parent):
        try:
            return _start(pgserver, REPO_PGDATA), REPO_PGDATA
        except Exception as exc:  # noqa: BLE001
            print(f"pgserver: {REPO_PGDATA} unusable ({type(exc).__name__})", file=sys.stderr)
    else:
        print(f"pgserver: {REPO_PGDATA.parent} cannot hold 0700 permissions (drvfs); "
              f"using {FALLBACK_PGDATA}", file=sys.stderr)
    return _start(pgserver, FALLBACK_PGDATA), FALLBACK_PGDATA


@pytest.fixture(scope="session")
def pg_url() -> str:
    """postgresql+asyncpg URL of a freshly migrated test database."""
    pgserver = pytest.importorskip("pgserver")
    srv, datadir = _server(pgserver)
    srv.psql(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE);")
    srv.psql(f"CREATE DATABASE {TEST_DB};")
    url = asyncpg_url(srv, TEST_DB)
    env = dict(os.environ, DATABASE_URL=url)
    proc = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND,
                          env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr[-3000:]
    yield url
    srv.cleanup()  # stop the embedded Postgres (device-safety rule 5)


@pytest.fixture
def test_settings(pg_url) -> Settings:
    return Settings(
        _env_file=None, environment="test", database_url=pg_url, jwt_secret="test-secret-" + "x" * 32,
        field_encryption_key=Fernet.generate_key().decode(), llm_provider="mock",
        backend_url="http://localhost:8000", login_rate_limit=5, chat_rate_limit=1000,
    )


@pytest.fixture
async def db_engine(test_settings):
    from sqlalchemy import text
    from sqlalchemy.pool import NullPool

    from app.db import make_engine

    engine = make_engine(test_settings.database_url, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    yield engine
    await engine.dispose()


@pytest.fixture
async def seeded(db_engine, test_settings):
    """Run the real seed command against the empty test database."""
    from app.db import make_sessionmaker
    from seeds.__main__ import seed

    env = {"SEED_PATIENT_PASSWORD": "patient-pass-123", "SEED_DOCTOR_PASSWORD": "doctor-pass-123",
           "SEED_ADMIN_PASSWORD": "admin-pass-123"}
    async with make_sessionmaker(db_engine)() as db:
        stats = await seed(db, test_settings, env=env)
    return stats


@pytest.fixture(scope="session")
def tiny_model(tmp_path_factory) -> Path:
    from tests.fakes import train_tiny_xgb

    return train_tiny_xgb(tmp_path_factory.mktemp("xgb") / "xgb_model.json")


@pytest.fixture
def redis():
    return fakeredis.aioredis.FakeRedis()


@pytest.fixture
def components(test_settings, tiny_model):
    from tests.fakes import make_components

    return make_components(test_settings, tiny_model)


@pytest.fixture
async def app(test_settings, db_engine, redis, components):
    from app.main import create_app

    application = create_app(test_settings, components=components, redis=redis)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app) -> AsyncIterator:
    import httpx

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as c:
        yield c


async def register(client, email: str, role: str = "patient", password: str = "s3cret-pass!",
                   name: str = "Test User") -> dict:
    r = await client.post("/api/v1/auth/register", json={
        "email": email, "password": password, "name": name, "role": role, "consent": True})
    assert r.status_code == 201, r.text
    return r.json()


async def login(client, email: str, password: str) -> dict:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()
