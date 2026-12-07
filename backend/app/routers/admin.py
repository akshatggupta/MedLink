"""Admin: verify self-registered doctors (decision D9)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.deps import AdminDep, SessionDep
from app.models import AuditLog, Doctor
from app.routers.scheduling import doctor_dict
from app.schemas import DoctorOut, DoctorVerifyIn

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/doctors", response_model=list[DoctorOut])
async def admin_doctors(user: AdminDep, db: SessionDep,
                        verified: bool | None = Query(None)) -> list[dict]:
    q = select(Doctor).order_by(Doctor.name)
    if verified is not None:
        q = q.where(Doctor.verified.is_(verified))
    return [doctor_dict(d) for d in (await db.scalars(q)).unique().all()]


@router.patch("/doctors/{doctor_id}", response_model=DoctorOut)
async def verify_doctor(doctor_id: uuid.UUID, body: DoctorVerifyIn, user: AdminDep,
                        db: SessionDep) -> dict:
    d = await db.get(Doctor, doctor_id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found")
    d.verified = body.verified
    db.add(AuditLog(actor_id=user.id, action="doctor.verify" if body.verified else "doctor.unverify",
                    entity="doctor", entity_id=str(d.id)))
    await db.commit()
    await db.refresh(d)
    return doctor_dict(d)
