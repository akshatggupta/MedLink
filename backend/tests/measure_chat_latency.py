"""Measure median POST /api/v1/chat latency in process (P5 acceptance: < 500 ms, mock LLM).

    cd backend && nice -n 15 python -m tests.measure_chat_latency [--n 40] [--provider mock]

Uses the REAL pipeline artefacts (load_components, exactly as the lifespan does), real
PostgreSQL (pgserver, seeded) for the doctor lookup and fakeredis for the session. Writes
``backend/tests/reports/chat_latency.json``. Exits 2 if the pipeline is not ready.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

OUT = Path(__file__).resolve().parent / "reports" / "chat_latency.json"
MESSAGES = [
    "I have had a fever, sore throat and a cough for two days",
    "my head hurts and I feel dizzy",
    "stomach pain and vomiting since last night",
    "itchy red rash on my arms",
    "pain in my knee when I walk",
    "I feel tired all the time and I am very thirsty",
    "burning when I pee",
    "my back hurts after lifting",
]


async def run(n: int, provider: str) -> dict:
    import fakeredis
    import httpx
    import pgserver
    from cryptography.fernet import Fernet

    from app.config import Settings
    from app.db import make_engine, make_sessionmaker
    from app.main import create_app
    from app.pipeline.orchestrator import load_components
    from seeds.__main__ import seed
    from tests.conftest import TEST_DB, _server, asyncpg_url

    srv, datadir = _server(pgserver)
    srv.psql(f"DROP DATABASE IF EXISTS {TEST_DB}_perf WITH (FORCE);")
    srv.psql(f"CREATE DATABASE {TEST_DB}_perf;")
    url = asyncpg_url(srv, f"{TEST_DB}_perf")
    import subprocess
    import sys

    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True,
                   cwd=Path(__file__).resolve().parents[1], env=dict(os.environ, DATABASE_URL=url))
    settings = Settings(_env_file=None, environment="test", database_url=url, jwt_secret="p" * 40,
                        field_encryption_key=Fernet.generate_key().decode(), llm_provider=provider,
                        chat_rate_limit=100000)
    engine = make_engine(url)
    async with make_sessionmaker(engine)() as db:
        await seed(db, settings, env={})
    await engine.dispose()

    t0 = time.perf_counter()
    comps = await asyncio.to_thread(load_components, settings)
    load_s = time.perf_counter() - t0
    if not comps.ready:
        return {"error": "pipeline not ready", "status": comps.status()}
    app = create_app(settings, components=comps, redis=fakeredis.aioredis.FakeRedis())
    times, statuses, providers = [], {}, {}
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as c:
            await c.post("/api/v1/chat", json={"message": MESSAGES[0]})  # warm-up
            for i in range(n):
                t = time.perf_counter()
                r = await c.post("/api/v1/chat", json={"message": MESSAGES[i % len(MESSAGES)],
                                                       "lat": 28.67, "lng": 77.43})
                times.append(time.perf_counter() - t)
                b = r.json()
                statuses[b.get("status")] = statuses.get(b.get("status"), 0) + 1
                providers[b.get("llm_provider")] = providers.get(b.get("llm_provider"), 0) + 1
    times.sort()
    return {
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "what": "in-process POST /api/v1/chat (httpx ASGI), real artefacts, pgserver Postgres, fakeredis",
        "llm_provider_setting": provider,
        "n_requests": n,
        "median_ms": round(statistics.median(times) * 1000, 1),
        "p95_ms": round(times[int(0.95 * (n - 1))] * 1000, 1),
        "max_ms": round(times[-1] * 1000, 1),
        "component_load_seconds": round(load_s, 2),
        "statuses": statuses,
        "providers": providers,
        "machine": {"platform": platform.platform(), "python": platform.python_version(),
                    "omp_threads": os.environ.get("OMP_NUM_THREADS")},
        "target_ms": 500,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--provider", default="mock")
    args = ap.parse_args()
    res = asyncio.run(run(args.n, args.provider))
    print(json.dumps(res, indent=1))
    if "error" in res:
        return 2
    OUT.parent.mkdir(parents=True, exist_ok=True)
    key = f"llm_{args.provider}"
    data = json.loads(OUT.read_text()) if OUT.exists() else {}
    data[key] = res
    OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
