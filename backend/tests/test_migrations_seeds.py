"""P5.2 migration matches the models (incl. the partial unique index); P5.4 seeds."""

import pytest

import json
from pathlib import Path

from sqlalchemy import text

SEEDS = Path(__file__).resolve().parents[1] / "seeds" / "doctors.json"


async def test_schema_and_partial_index(db_engine):
    async with db_engine.connect() as conn:
        idx = (await conn.execute(text(
            "SELECT indexdef FROM pg_indexes WHERE indexname='uq_appointments_doctor_slot_scheduled'"
        ))).scalar()
        email_idx = (await conn.execute(text(
            "SELECT indexdef FROM pg_indexes WHERE indexname='uq_users_email_lower'"))).scalar()
    assert "UNIQUE" in idx and "(doctor_id, slot_start)" in idx
    assert "status = 'scheduled'" in idx
    assert "UNIQUE" in email_idx and "lower" in email_idx


async def test_migration_matches_models(db_engine):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app import models  # noqa: F401
    from app.db import Base

    def diff(sync_conn):
        ctx = MigrationContext.configure(sync_conn)
        return compare_metadata(ctx, Base.metadata)

    async with db_engine.connect() as conn:
        d = await conn.run_sync(diff)
    assert d == [], d


async def test_seed_is_idempotent_and_complete(db_engine, seeded, test_settings):
    from app.db import make_sessionmaker
    from seeds.__main__ import seed

    assert seeded["doctors_created"] >= 60 and seeded["accounts_created"] == 3
    async with make_sessionmaker(db_engine)() as db:
        again = await seed(db, test_settings, env={})
    assert again["doctors_created"] == 0 and again["specialties"] == 0
    assert again["accounts_created"] == 0
    async with db_engine.connect() as conn:
        per_spec = (await conn.execute(text(
            "SELECT s.name, count(d.id) FROM specialties s LEFT JOIN doctors d ON d.specialty_id=s.id "
            "GROUP BY s.name"))).all()
        n_users = (await conn.execute(text("SELECT count(*) FROM users"))).scalar()
        linked = (await conn.execute(text(
            "SELECT count(*) FROM doctors d JOIN users u ON u.id=d.user_id WHERE u.role='doctor'"))).scalar()
        n_sched = (await conn.execute(text("SELECT count(DISTINCT doctor_id) FROM doctor_schedules"))).scalar()
    assert len(per_spec) == 23 and min(c for _, c in per_spec) >= 2
    assert n_users == 3 and linked == 1
    assert n_sched >= 60


async def test_seed_skips_accounts_without_passwords(db_engine, test_settings):
    from app.db import make_sessionmaker
    from seeds.__main__ import seed

    async with make_sessionmaker(db_engine)() as db:
        stats = await seed(db, test_settings, env={})
    assert stats["accounts_created"] == 0 and stats["accounts_skipped"] == 3


def test_seed_data_is_fictitious_and_local():
    data = json.loads(SEEDS.read_text(encoding="utf-8"))
    assert "FICTITIOUS" in data["_note"]
    docs = data["doctors"]
    assert len(docs) >= 60
    for d in docs:
        assert d["bio"].startswith("Fictitious profile")
        assert d["city"] in {"Ghaziabad", "Delhi", "Noida", "Gurugram"}
        assert 28.3 < d["lat"] < 28.9 and 76.9 < d["lng"] < 77.6
        assert d["fee_inr"] > 0 and d["schedule"]


async def test_email_unique_case_insensitive(db_engine):
    from sqlalchemy.exc import IntegrityError

    ins = text("INSERT INTO users (id, email, password_hash, name, role) "
               "VALUES (gen_random_uuid(), :e, 'x', 'n', 'patient')")
    async with db_engine.begin() as conn:
        await conn.execute(ins, {"e": "Case@Example.com"})
    with pytest.raises(IntegrityError):
        async with db_engine.begin() as conn:
            await conn.execute(ins, {"e": "case@example.COM"})
