"""Current user, DPDP access (export) and erasure (delete) — P5.15."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Response
from sqlalchemy import delete, select, update

from app.crypto import get_cipher
from app.deps import SessionDep, SettingsDep, UserDep
from app.models import Appointment, AppointmentStatus, AuditLog, Doctor, User
from app.routers.auth import user_out
from app.schemas import MePatch, OkOut, UserOut
from app.security import clear_auth_cookies

router = APIRouter(prefix="/me", tags=["me"])


@router.get("", response_model=UserOut)
async def get_me(user: UserDep, db: SessionDep) -> UserOut:
    doctor_id = await db.scalar(select(Doctor.id).where(Doctor.user_id == user.id))
    return user_out(user, doctor_id)


@router.patch("", response_model=UserOut)
async def patch_me(body: MePatch, user: UserDep, db: SessionDep) -> UserOut:
    if body.name is not None:
        user.name = body.name.strip()
    if body.phone is not None:
        user.phone_enc = get_cipher().encrypt(body.phone.strip() or None)
    db.add(AuditLog(actor_id=user.id, action="user.update", entity="user", entity_id=str(user.id)))
    await db.commit()
    await db.refresh(user)
    doctor_id = await db.scalar(select(Doctor.id).where(Doctor.user_id == user.id))
    return user_out(user, doctor_id)


@router.get("/export")
async def export_me(user: UserDep, db: SessionDep) -> dict:
    """Everything stored about the caller, as JSON (DPDP right of access). Chat messages are
    not included because they are never stored."""
    cipher = get_cipher()
    appts = (await db.scalars(
        select(Appointment).where(Appointment.patient_id == user.id).order_by(Appointment.slot_start)
    )).unique().all()
    doctor = await db.scalar(select(Doctor).where(Doctor.user_id == user.id))
    audit = (await db.scalars(
        select(AuditLog).where(AuditLog.actor_id == user.id).order_by(AuditLog.at)
    )).all()
    db.add(AuditLog(actor_id=user.id, action="user.export", entity="user", entity_id=str(user.id)))
    await db.commit()
    return {
        "exported_at": datetime.now(UTC).isoformat(),
        "user": {
            "id": str(user.id), "email": user.email, "name": user.name, "role": user.role.value,
            "phone": cipher.decrypt(user.phone_enc),
            "consent_at": user.consent_at.isoformat() if user.consent_at else None,
            "consent_version": user.consent_version,
            "created_at": user.created_at.isoformat(),
        },
        "appointments": [
            {
                "id": str(a.id), "doctor_id": str(a.doctor_id), "doctor_name": a.doctor.name,
                "slot_start": a.slot_start.isoformat(), "slot_end": a.slot_end.isoformat(),
                "status": a.status.value, "notes": cipher.decrypt(a.notes_enc),
                "created_at": a.created_at.isoformat(),
            }
            for a in appts
        ],
        "doctor_profile": (
            {"id": str(doctor.id), "name": doctor.name, "specialty": doctor.specialty.name,
             "schedule": [
                 {"weekday": s.weekday, "start_time": s.start_time.isoformat(),
                  "end_time": s.end_time.isoformat(), "slot_minutes": s.slot_minutes}
                 for s in doctor.schedules]}
            if doctor else None
        ),
        "audit_log": [
            {"action": a.action, "entity": a.entity, "entity_id": a.entity_id, "at": a.at.isoformat()}
            for a in audit
        ],
        "chat_messages": "not stored (the server keeps no chat history)",
    }


@router.delete("", response_model=OkOut)
async def delete_me(user: UserDep, db: SessionDep, response: Response, settings: SettingsDep) -> OkOut:
    """Erase the account (DPDP right to erasure / consent withdrawal): future appointments are
    cancelled, past ones are kept for the doctor's records but anonymised (no patient link,
    notes removed), a doctor profile is unlinked and hidden, and the user row is deleted."""
    now = datetime.now(UTC)
    await db.execute(
        update(Appointment)
        .where(Appointment.patient_id == user.id, Appointment.status == AppointmentStatus.scheduled,
               Appointment.slot_start > now)
        .values(status=AppointmentStatus.cancelled)
    )
    await db.execute(
        update(Appointment).where(Appointment.patient_id == user.id)
        .values(patient_id=None, notes_enc=None)
    )
    await db.execute(update(Doctor).where(Doctor.user_id == user.id).values(user_id=None, verified=False))
    await db.execute(update(AuditLog).where(AuditLog.actor_id == user.id).values(actor_id=None))
    db.add(AuditLog(actor_id=None, action="user.delete", entity="user", entity_id=None))
    await db.execute(delete(User).where(User.id == user.id))
    await db.commit()
    clear_auth_cookies(response, settings)
    return OkOut()
