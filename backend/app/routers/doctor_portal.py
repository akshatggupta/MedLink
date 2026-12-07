"""Doctor dashboard endpoints (P5.9): own appointments only, status updates, weekly schedule."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import delete, select

from app.deps import DoctorUserDep, SessionDep
from app.models import Appointment, AppointmentStatus, AuditLog, Doctor, DoctorSchedule, User
from app.routers.appointments import appt_out
from app.routers.scheduling import TZ
from app.schemas import AppointmentOut, DoctorAppointmentPatch, DoctorDetailOut, ScheduleIn, ScheduleItem
from app.routers.scheduling import doctor_dict

router = APIRouter(prefix="/doctor", tags=["doctor"])


async def _my_doctor(db, user: User) -> Doctor:
    d = await db.scalar(select(Doctor).where(Doctor.user_id == user.id))
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No doctor profile for this account")
    return d


def _detail(d: Doctor) -> dict:
    out = doctor_dict(d)
    out["schedule"] = [
        ScheduleItem(weekday=s.weekday, start_time=s.start_time, end_time=s.end_time,
                     slot_minutes=s.slot_minutes) for s in d.schedules
    ]
    return out


@router.get("/profile", response_model=DoctorDetailOut)
async def my_profile(user: DoctorUserDep, db: SessionDep) -> dict:
    return _detail(await _my_doctor(db, user))


@router.get("/appointments", response_model=list[AppointmentOut])
async def doctor_appointments(
    user: DoctorUserDep, db: SessionDep,
    day: date | None = Query(None, alias="date", description="YYYY-MM-DD in Asia/Kolkata"),
    status_: AppointmentStatus | None = Query(None, alias="status"),
) -> list[dict]:
    d = await _my_doctor(db, user)
    q = (select(Appointment, User.name)
         .outerjoin(User, Appointment.patient_id == User.id)
         .where(Appointment.doctor_id == d.id))
    if day is not None:
        start = datetime.combine(day, time(0), tzinfo=TZ)
        q = q.where(Appointment.slot_start >= start, Appointment.slot_start < start + timedelta(days=1))
    if status_ is not None:
        q = q.where(Appointment.status == status_)
    rows = (await db.execute(q.order_by(Appointment.slot_start))).unique().all()
    return [appt_out(a, name, with_patient=True) for a, name in rows]


@router.patch("/appointments/{appt_id}", response_model=AppointmentOut)
async def doctor_update(appt_id: uuid.UUID, body: DoctorAppointmentPatch, user: DoctorUserDep,
                        db: SessionDep) -> dict:
    d = await _my_doctor(db, user)
    a = await db.get(Appointment, appt_id)
    if a is None or a.doctor_id != d.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Appointment not found")
    if a.status != AppointmentStatus.scheduled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only scheduled appointments can be updated")
    a.status = AppointmentStatus(body.status)
    db.add(AuditLog(actor_id=user.id, action=f"appointment.{body.status}", entity="appointment",
                    entity_id=str(a.id)))
    await db.commit()
    await db.refresh(a)
    name = await db.scalar(select(User.name).where(User.id == a.patient_id)) if a.patient_id else None
    return appt_out(a, name, with_patient=True)


@router.put("/schedule", response_model=DoctorDetailOut)
async def put_schedule(body: ScheduleIn, user: DoctorUserDep, db: SessionDep) -> dict:
    """Replace the weekly hours. Existing appointments are kept."""
    d = await _my_doctor(db, user)
    by_day: dict[int, list[ScheduleItem]] = {}
    for it in body.items:
        by_day.setdefault(it.weekday, []).append(it)
    for items in by_day.values():
        items.sort(key=lambda i: i.start_time)
        for a, b in zip(items, items[1:]):
            if b.start_time < a.end_time:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Schedule blocks overlap")
    await db.execute(delete(DoctorSchedule).where(DoctorSchedule.doctor_id == d.id))
    for it in body.items:
        db.add(DoctorSchedule(doctor_id=d.id, weekday=it.weekday, start_time=it.start_time,
                              end_time=it.end_time, slot_minutes=it.slot_minutes))
    db.add(AuditLog(actor_id=user.id, action="schedule.update", entity="doctor", entity_id=str(d.id)))
    doctor_id = d.id  # read before expiring: an expired attribute would lazy-load outside the async context
    await db.commit()
    db.expire(d)
    d = await db.get(Doctor, doctor_id, populate_existing=True)
    return _detail(d)
