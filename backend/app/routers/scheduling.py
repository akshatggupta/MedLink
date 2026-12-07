"""Shared helpers for doctors and appointments: slots, haversine distance, serialisation.

Open slots are computed from ``doctor_schedules`` minus scheduled appointments (03 §6) in the
clinic's timezone, Asia/Kolkata, and returned as ISO-8601 with offset (P5.8).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Float, and_, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Appointment, AppointmentStatus, Doctor, DoctorSchedule, Specialty

TZ = ZoneInfo("Asia/Kolkata")
EARTH_KM = 6371.0
MAX_BOOKING_DAYS = 90


def now_utc() -> datetime:
    return datetime.now(UTC)


def to_ist(dt: datetime) -> datetime:
    """Aware datetime in IST; a naive input is taken to be clinic local time."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def iter_slots(schedules: Iterable[DoctorSchedule], start: datetime, end: datetime
               ) -> Iterator[tuple[datetime, datetime]]:
    """All schedule slots with start in [start, end), in IST, chronological."""
    start, end = to_ist(start), to_ist(end)
    by_day: dict[int, list[DoctorSchedule]] = {}
    for s in schedules:
        by_day.setdefault(int(s.weekday), []).append(s)
    day: date = start.date()
    while day <= end.date():
        for s in sorted(by_day.get(day.weekday(), []), key=lambda r: r.start_time):
            step = timedelta(minutes=int(s.slot_minutes))
            cur = datetime.combine(day, s.start_time, tzinfo=TZ)
            stop = datetime.combine(day, s.end_time, tzinfo=TZ)
            while cur + step <= stop:
                if start <= cur < end:
                    yield cur, cur + step
                cur += step
        day += timedelta(days=1)


def slot_end_for(schedules: Iterable[DoctorSchedule], slot_start: datetime) -> datetime | None:
    """slot_end if ``slot_start`` is exactly one of the schedule's slots, else None."""
    st = to_ist(slot_start)
    if st.second or st.microsecond:
        return None
    for s, e in iter_slots(schedules, st, st + timedelta(minutes=1)):
        if s == st:
            return e
    return None


async def booked_starts(db: AsyncSession, doctor_id: uuid.UUID, start: datetime, end: datetime
                        ) -> set[datetime]:
    rows = await db.scalars(
        select(Appointment.slot_start).where(
            Appointment.doctor_id == doctor_id,
            Appointment.status == AppointmentStatus.scheduled,
            Appointment.slot_start >= start,
            Appointment.slot_start < end,
        )
    )
    return {r.astimezone(UTC) for r in rows}


async def open_slots(db: AsyncSession, doctor: Doctor, start: datetime, end: datetime,
                     limit: int | None = None) -> list[datetime]:
    start = max(to_ist(start), now_utc().astimezone(TZ))
    if end <= start:
        return []
    taken = await booked_starts(db, doctor.id, start, end)
    out = []
    for s, _ in iter_slots(doctor.schedules, start, end):
        if s <= now_utc():
            continue
        if s.astimezone(UTC) in taken:
            continue
        out.append(s)
        if limit and len(out) >= limit:
            break
    return out


def distance_expr(lat: float, lng: float):
    """Great-circle distance in km (haversine), computed in SQL."""
    lat_r = func.radians(cast(lat, Float))
    dlat = func.radians(Doctor.lat - lat)
    dlng = func.radians(Doctor.lng - lng)
    a = func.power(func.sin(dlat / 2), 2) + func.cos(lat_r) * func.cos(
        func.radians(Doctor.lat)
    ) * func.power(func.sin(dlng / 2), 2)
    return 2 * EARTH_KM * func.asin(func.sqrt(func.least(1.0, a)))


def doctor_dict(d: Doctor, distance_km: float | None = None) -> dict:
    return {
        "id": d.id,
        "name": d.name,
        "specialty": d.specialty.name,
        "qualifications": d.qualifications,
        "bio": d.bio,
        "experience_years": d.experience_years,
        "fee_inr": d.fee_inr,
        "clinic_name": d.clinic_name,
        "address": d.address,
        "city": d.city,
        "lat": d.lat,
        "lng": d.lng,
        "languages": list(d.languages or []),
        "rating": float(d.rating) if d.rating is not None else None,
        "image_url": d.image_url,
        "distance_km": round(float(distance_km), 2) if distance_km is not None else None,
    }


async def nearest_doctors(db: AsyncSession, specialty: str, lat: float | None, lng: float | None,
                          limit: int = 3) -> list[dict]:
    """Top doctors of a specialty for the chat reply (03 §4 step 10), with their next slot."""
    cols = [Doctor]
    dist = None
    if lat is not None and lng is not None:
        dist = distance_expr(lat, lng).label("distance_km")
        cols.append(dist)
    q = (
        select(*cols)
        .join(Specialty, Doctor.specialty_id == Specialty.id)
        .where(and_(Doctor.verified.is_(True), func.lower(Specialty.name) == specialty.lower()))
    )
    if dist is not None:
        q = q.order_by(dist.asc().nulls_last(), Doctor.name)
    else:
        q = q.order_by(Doctor.rating.desc().nulls_last(), Doctor.name)
    rows = (await db.execute(q.limit(limit))).unique().all()
    out = []
    now = now_utc()
    for row in rows:
        d: Doctor = row[0]
        nxt = await open_slots(db, d, now, now + timedelta(days=14), limit=1)
        out.append({
            "id": d.id, "name": d.name, "specialty": d.specialty.name,
            "clinic_name": d.clinic_name, "lat": d.lat, "lng": d.lng, "fee_inr": d.fee_inr,
            "distance_km": round(float(row[1]), 2) if dist is not None and row[1] is not None else None,
            "next_slot": nxt[0].isoformat() if nxt else None,
        })
    return out
