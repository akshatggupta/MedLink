"""Specialties, doctor search and open slots (P5.7, P5.8)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Query, status
from redis.exceptions import RedisError
from sqlalchemy import func, or_, select

from app.deps import RedisDep, SessionDep, SettingsDep
from app.models import Doctor, Specialty
from app.routers.scheduling import TZ, distance_expr, doctor_dict, now_utc, open_slots, to_ist
from app.schemas import DoctorDetailOut, DoctorPage, ScheduleItem, SlotsOut, SpecialtyOut

router = APIRouter(tags=["doctors"])
MAX_SLOT_RANGE_DAYS = 31


@router.get("/specialties", response_model=list[SpecialtyOut])
async def list_specialties(db: SessionDep) -> list[Specialty]:
    return list((await db.scalars(select(Specialty).order_by(Specialty.name))).all())


@router.get("/doctors", response_model=DoctorPage)
async def list_doctors(
    db: SessionDep, redis: RedisDep, settings: SettingsDep,
    specialty: str | None = Query(None, max_length=80),
    q: str | None = Query(None, max_length=80, description="Text search: name, clinic, city, specialty"),
    lat: float | None = Query(None, ge=-90, le=90),
    lng: float | None = Query(None, ge=-180, le=180),
    radius_km: float | None = Query(None, gt=0, le=500),
    page: int = Query(1, ge=1, le=1000),
    page_size: int = Query(20, ge=1, le=50),
) -> dict:
    """Verified doctors only. Sorted by haversine distance when lat/lng are given, else by
    rating. List responses are cached in Redis for 60 s."""
    if (lat is None) != (lng is None):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "lat and lng go together")
    if radius_km is not None and lat is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "radius_km needs lat and lng")
    params = {"specialty": specialty, "q": q, "lat": lat, "lng": lng, "radius_km": radius_km,
              "page": page, "page_size": page_size}
    key = "cache:doctors:" + hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:40]
    try:
        cached = await redis.get(key)
        if cached:
            return json.loads(cached)
    except RedisError:
        cached = None

    dist = distance_expr(lat, lng).label("distance_km") if lat is not None else None
    base = select(Doctor.id).join(Specialty, Doctor.specialty_id == Specialty.id).where(
        Doctor.verified.is_(True)
    )
    if specialty:
        base = base.where(func.lower(Specialty.name) == specialty.strip().lower())
    if q:
        like = f"%{q.strip().replace('%', '').replace('_', '')}%"
        base = base.where(or_(Doctor.name.ilike(like), Doctor.clinic_name.ilike(like),
                              Doctor.city.ilike(like), Specialty.name.ilike(like)))
    if dist is not None and radius_km is not None:
        base = base.where(distance_expr(lat, lng) <= radius_km)
    total = await db.scalar(select(func.count()).select_from(base.subquery()))

    cols = [Doctor] + ([dist] if dist is not None else [])
    stmt = select(*cols).where(Doctor.id.in_(base))
    if dist is not None:
        stmt = stmt.order_by(dist.asc().nulls_last(), Doctor.name)
    else:
        stmt = stmt.order_by(Doctor.rating.desc().nulls_last(), Doctor.name)
    rows = (await db.execute(stmt.offset((page - 1) * page_size).limit(page_size))).unique().all()
    items = [doctor_dict(r[0], r[1] if dist is not None else None) for r in rows]
    out = {"items": items, "total": int(total or 0), "page": page, "page_size": page_size}
    data = DoctorPage.model_validate(out).model_dump(mode="json")
    try:
        await redis.set(key, json.dumps(data), ex=settings.doctor_list_cache_seconds)
    except RedisError:
        pass
    return data


async def _get_verified(db, doctor_id: uuid.UUID) -> Doctor:
    d = await db.get(Doctor, doctor_id)
    if d is None or not d.verified:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found")
    return d


@router.get("/doctors/{doctor_id}", response_model=DoctorDetailOut)
async def get_doctor(doctor_id: uuid.UUID, db: SessionDep) -> dict:
    d = await _get_verified(db, doctor_id)
    out = doctor_dict(d)
    out["schedule"] = [
        ScheduleItem(weekday=s.weekday, start_time=s.start_time, end_time=s.end_time,
                     slot_minutes=s.slot_minutes)
        for s in d.schedules
    ]
    return out


@router.get("/doctors/{doctor_id}/slots", response_model=SlotsOut)
async def get_slots(
    doctor_id: uuid.UUID, db: SessionDep,
    from_: datetime | None = Query(None, alias="from", description="ISO-8601; default now"),
    to: datetime | None = Query(None, description="ISO-8601; default from + 7 days (max 31)"),
) -> dict:
    """Open slots only: the weekly schedule minus scheduled appointments, future only, in
    Asia/Kolkata, ISO-8601 with offset."""
    d = await _get_verified(db, doctor_id)
    start = to_ist(from_) if from_ else now_utc().astimezone(TZ)
    end = to_ist(to) if to else start + timedelta(days=7)
    if end - start > timedelta(days=MAX_SLOT_RANGE_DAYS):
        end = start + timedelta(days=MAX_SLOT_RANGE_DAYS)
    slots = await open_slots(db, d, start, end)
    return {"doctor_id": d.id, "timezone": "Asia/Kolkata", "slots": [s.isoformat() for s in slots]}
