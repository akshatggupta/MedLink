"""Seed the database (P5.4). Run from backend/ after ``alembic upgrade head``:

    python -m seeds

Idempotent: specialties are upserted by name, doctors by a stable id derived from their seed
key (uuid5), demo accounts by e-mail; schedules are only created for doctors seen for the first
time (a doctor's own later schedule edits survive a re-run). Demo passwords come from the
environment (SEED_PATIENT_PASSWORD, SEED_DOCTOR_PASSWORD, SEED_ADMIN_PASSWORD); an account
whose password is not set is skipped with a warning. Everything seeded is fictitious.
"""

from __future__ import annotations

import asyncio
import csv
import json
import os
import sys
import uuid
from datetime import UTC, datetime, time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import make_engine, make_sessionmaker
from app.models import Doctor, DoctorSchedule, Role, Specialty, User
from app.security import hash_password

HERE = Path(__file__).resolve().parent
DOCTORS_JSON = HERE / "doctors.json"
NAMESPACE = uuid.UUID("6f1c2d3e-4b5a-4c7d-8e9f-319031903190")
FALLBACK_SPECIALTIES = [
    "General Physician", "Cardiology", "Dermatology", "Neurology", "Orthopedics", "Pediatrics",
    "Psychiatry", "ENT", "Gastroenterology", "Pulmonology", "Endocrinology", "Nephrology",
    "Urology", "Gynecology & Obstetrics", "Ophthalmology", "Oncology", "Rheumatology",
    "Infectious Disease", "Dentistry", "General Surgery", "Hematology", "Allergy & Immunology",
    "Emergency Medicine",
]
DEMO_ACCOUNTS = [
    # (role, env var for password, env var for e-mail, default e-mail, display name)
    (Role.patient, "SEED_PATIENT_PASSWORD", "SEED_PATIENT_EMAIL", "patient.demo@example.com",
     "Demo Patient (fictitious)"),
    (Role.doctor, "SEED_DOCTOR_PASSWORD", "SEED_DOCTOR_EMAIL", "doctor.demo@example.com",
     "Demo Doctor (fictitious)"),
    (Role.admin, "SEED_ADMIN_PASSWORD", "SEED_ADMIN_EMAIL", "admin.demo@example.com",
     "Demo Admin (fictitious)"),
]


def load_specialties(settings: Settings) -> list[tuple[str, str | None]]:
    p = Path(settings.tables_dir) / "specialties.csv"
    if p.exists():
        with open(p, encoding="utf-8", newline="") as f:
            rows = [(r["name"].strip(), (r.get("icon") or "").strip() or None)
                    for r in csv.DictReader(f) if r.get("name")]
        if rows:
            return rows
    print(f"seeds: {p} not found, using the built-in list of {len(FALLBACK_SPECIALTIES)}")
    return [(n, None) for n in FALLBACK_SPECIALTIES]


def doctor_uuid(key: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"doctor:{key}")


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


async def seed(db: AsyncSession, settings: Settings, env: dict[str, str] | None = None) -> dict:
    env = dict(os.environ if env is None else env)
    stats = {"specialties": 0, "doctors_created": 0, "doctors_updated": 0, "accounts_created": 0,
             "accounts_skipped": 0}

    # specialties
    existing = {s.name: s for s in (await db.scalars(select(Specialty))).all()}
    for name, icon in load_specialties(settings):
        if name in existing:
            if icon and existing[name].icon != icon:
                existing[name].icon = icon
        else:
            sp = Specialty(name=name, icon=icon)
            db.add(sp)
            existing[name] = sp
            stats["specialties"] += 1
    await db.flush()

    # doctors
    data = json.loads(DOCTORS_JSON.read_text(encoding="utf-8"))["doctors"]
    first_doctor_id = None
    for d in data:
        did = doctor_uuid(d["key"])
        first_doctor_id = first_doctor_id or did
        spec = existing.get(d["specialty"]) or existing["General Physician"]
        fields = dict(
            name=d["name"], specialty_id=spec.id, qualifications=d["qualifications"], bio=d["bio"],
            experience_years=d["experience_years"], fee_inr=d["fee_inr"],
            clinic_name=d["clinic_name"], address=d["address"], city=d["city"], lat=d["lat"],
            lng=d["lng"], languages=d["languages"], rating=d["rating"], image_url=d["image_url"],
            verified=True,
        )
        doc = await db.get(Doctor, did)
        if doc is None:
            doc = Doctor(id=did, **fields)
            db.add(doc)
            for s in d["schedule"]:
                db.add(DoctorSchedule(doctor_id=did, weekday=s["weekday"], start_time=_t(s["start_time"]),
                                      end_time=_t(s["end_time"]), slot_minutes=s["slot_minutes"]))
            stats["doctors_created"] += 1
        else:
            for k, v in fields.items():
                setattr(doc, k, v)
            stats["doctors_updated"] += 1
    await db.flush()

    # demo accounts (fictitious; passwords from the environment only)
    for role, pw_var, email_var, default_email, display in DEMO_ACCOUNTS:
        email = env.get(email_var, default_email).strip().lower()
        password = env.get(pw_var, "")
        user = await db.scalar(select(User).where(User.email == email))
        if user is None:
            if not password:
                print(f"seeds: {pw_var} is not set — skipping the demo {role.value} account")
                stats["accounts_skipped"] += 1
                continue
            user = User(email=email, password_hash=hash_password(password), name=display, role=role,
                        consent_at=datetime.now(UTC), consent_version=settings.consent_version)
            db.add(user)
            await db.flush()
            stats["accounts_created"] += 1
        if role == Role.doctor and first_doctor_id is not None:
            linked = await db.scalar(select(Doctor).where(Doctor.user_id == user.id))
            if linked is None:
                doc = await db.get(Doctor, first_doctor_id)
                if doc is not None and doc.user_id is None:
                    doc.user_id = user.id
    await db.commit()
    return stats


async def main() -> int:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        async with make_sessionmaker(engine)() as db:
            stats = await seed(db, settings)
    finally:
        await engine.dispose()
    print("seeds: done", json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
