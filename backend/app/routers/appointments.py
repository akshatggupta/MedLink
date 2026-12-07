"""Patient appointments (P5.9). Double booking is prevented by the partial unique index
``(doctor_id, slot_start) WHERE status = 'scheduled'``; its IntegrityError becomes 409."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import metrics
from app.crypto import get_cipher
from app.deps import PatientDep, SessionDep
from app.models import Appointment, AppointmentStatus, AuditLog, Doctor, User
from app.routers.scheduling import MAX_BOOKING_DAYS, now_utc, slot_end_for, to_ist
from app.schemas import AppointmentIn, AppointmentOut, AppointmentPatch

router = APIRouter(tags=["appointments"])
SLOT_TAKEN = "That slot has just been booked. Please choose another."


def appt_out(a: Appointment, patient_name: str | None = None, with_patient: bool = False) -> dict:
    return {
        "id": a.id, "doctor_id": a.doctor_id, "doctor_name": a.doctor.name,
        "specialty": a.doctor.specialty.name, "clinic_name": a.doctor.clinic_name,
        "address": a.doctor.address,
        "patient_name": patient_name if with_patient else None,
        "slot_start": to_ist(a.slot_start), "slot_end": to_ist(a.slot_end),
        "status": a.status.value, "notes": get_cipher().decrypt(a.notes_enc),
        "created_at": a.created_at,
    }


def _validate_slot(doctor: Doctor, slot_start) -> tuple:
    st = to_ist(slot_start)
    if st <= now_utc():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The slot must be in the future")
    if st > now_utc() + timedelta(days=MAX_BOOKING_DAYS):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The slot is too far ahead")
    end = slot_end_for(doctor.schedules, st)
    if end is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The doctor has no slot at that time")
    return st, end


@router.post("/appointments", response_model=AppointmentOut, status_code=status.HTTP_201_CREATED)
async def book(body: AppointmentIn, user: PatientDep, db: SessionDep) -> dict:
    doctor = await db.get(Doctor, body.doctor_id)
    if doctor is None or not doctor.verified:
        metrics.BOOKINGS.labels(result="invalid").inc()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found")
    try:
        st, end = _validate_slot(doctor, body.slot_start)
    except HTTPException:
        metrics.BOOKINGS.labels(result="invalid").inc()
        raise
    appt = Appointment(
        patient_id=user.id, doctor_id=doctor.id, slot_start=st, slot_end=end,
        status=AppointmentStatus.scheduled, notes_enc=get_cipher().encrypt(body.notes),
    )
    db.add(appt)
    try:
        await db.flush()
        db.add(AuditLog(actor_id=user.id, action="appointment.create", entity="appointment",
                        entity_id=str(appt.id)))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        metrics.BOOKINGS.labels(result="conflict").inc()
        raise HTTPException(status.HTTP_409_CONFLICT, SLOT_TAKEN) from None
    metrics.BOOKINGS.labels(result="created").inc()
    await db.refresh(appt)
    return appt_out(appt)


@router.get("/appointments", response_model=list[AppointmentOut])
async def my_appointments(
    user: PatientDep, db: SessionDep,
    status_: AppointmentStatus | None = Query(None, alias="status"),
) -> list[dict]:
    q = select(Appointment).where(Appointment.patient_id == user.id)
    if status_ is not None:
        q = q.where(Appointment.status == status_)
    rows = (await db.scalars(q.order_by(Appointment.slot_start.desc()))).unique().all()
    return [appt_out(a) for a in rows]


async def _own(db, appt_id: uuid.UUID, user: User) -> Appointment:
    a = await db.get(Appointment, appt_id)
    # same 404 for "missing" and "someone else's": no existence oracle
    if a is None or a.patient_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Appointment not found")
    return a


@router.patch("/appointments/{appt_id}", response_model=AppointmentOut)
async def change_appointment(appt_id: uuid.UUID, body: AppointmentPatch, user: PatientDep,
                             db: SessionDep) -> dict:
    a = await _own(db, appt_id, user)
    if a.status != AppointmentStatus.scheduled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only scheduled appointments can be changed")
    if body.action == "cancel":
        a.status = AppointmentStatus.cancelled
        action = "appointment.cancel"
    else:
        doctor = await db.get(Doctor, a.doctor_id)
        st, end = _validate_slot(doctor, body.slot_start)
        a.slot_start, a.slot_end = st, end
        action = "appointment.reschedule"
    try:
        db.add(AuditLog(actor_id=user.id, action=action, entity="appointment", entity_id=str(a.id)))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        metrics.BOOKINGS.labels(result="conflict").inc()
        raise HTTPException(status.HTTP_409_CONFLICT, SLOT_TAKEN) from None
    if body.action == "reschedule":
        metrics.BOOKINGS.labels(result="rescheduled").inc()
    else:
        metrics.BOOKINGS.labels(result="cancelled").inc()
    await db.refresh(a)
    return appt_out(a)
