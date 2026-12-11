"""Pydantic v2 request/response models (03-target-architecture.md §5)."""

from __future__ import annotations

import datetime as _dt
import re
import uuid
from datetime import date, datetime, time
from typing import Literal

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                       r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")


def _email(v: str) -> str:
    v = v.strip().lower()
    if len(v) > 254 or not _EMAIL_RE.match(v):
        raise ValueError("not a valid e-mail address")
    return v


# Plain validation (no extra dependency); the address is normalised to lower case.
Email = Annotated[str, AfterValidator(_email)]

UrgencyStr = Literal["self_care", "routine", "urgent", "emergency"]
ChatStatusStr = Literal["ok", "out_of_scope", "insufficient_evidence"]


# ---------------- auth / users ----------------
class RegisterIn(BaseModel):
    email: Email
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=120)
    role: Literal["patient", "doctor"] = "patient"
    consent: bool = Field(description="Must be true: free and informed consent (DPDP Act 2023)")
    specialty: str | None = Field(None, description="Doctors only; defaults to General Physician")

    @field_validator("consent")
    @classmethod
    def _consent(cls, v: bool) -> bool:
        if v is not True:
            raise ValueError("consent must be true to create an account")
        return v


class LoginIn(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: Literal["patient", "doctor", "admin"]
    phone: str | None = None
    consent_at: datetime | None = None
    consent_version: str | None = None
    created_at: datetime
    doctor_id: uuid.UUID | None = None


class MePatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    phone: str | None = Field(None, max_length=20, pattern=r"^[0-9+\- ]*$")


class OkOut(BaseModel):
    ok: bool = True


# ---------------- doctors ----------------
class SpecialtyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    icon: str | None = None


class ScheduleItem(BaseModel):
    weekday: int = Field(ge=0, le=6, description="0 = Monday … 6 = Sunday")
    start_time: time
    end_time: time
    slot_minutes: int = Field(30, ge=5, le=240)

    @model_validator(mode="after")
    def _order(self) -> ScheduleItem:
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        return self


class DoctorOut(BaseModel):
    id: uuid.UUID
    name: str
    specialty: str
    qualifications: str | None = None
    bio: str | None = None
    experience_years: int | None = None
    fee_inr: int | None = None
    clinic_name: str | None = None
    address: str | None = None
    city: str | None = None
    lat: float | None = None
    lng: float | None = None
    languages: list[str] = []
    rating: float | None = None
    image_url: str | None = None
    distance_km: float | None = None


class DoctorDetailOut(DoctorOut):
    schedule: list[ScheduleItem] = []


class DoctorPage(BaseModel):
    items: list[DoctorOut]
    total: int
    page: int
    page_size: int


class SlotsOut(BaseModel):
    doctor_id: uuid.UUID
    timezone: str = "Asia/Kolkata"
    slots: list[datetime]


class ScheduleIn(BaseModel):
    items: list[ScheduleItem] = Field(max_length=42)


# ---------------- appointments ----------------
class AppointmentIn(BaseModel):
    doctor_id: uuid.UUID
    slot_start: datetime
    notes: str | None = Field(None, max_length=500)


class AppointmentPatch(BaseModel):
    action: Literal["cancel", "reschedule"]
    slot_start: datetime | None = None

    @model_validator(mode="after")
    def _need_slot(self) -> AppointmentPatch:
        if self.action == "reschedule" and self.slot_start is None:
            raise ValueError("slot_start is required to reschedule")
        return self


class DoctorAppointmentPatch(BaseModel):
    status: Literal["completed", "cancelled", "no_show"]


class AppointmentOut(BaseModel):
    id: uuid.UUID
    doctor_id: uuid.UUID
    doctor_name: str
    specialty: str
    clinic_name: str | None = None
    address: str | None = None
    patient_name: str | None = None
    slot_start: datetime
    slot_end: datetime
    status: Literal["scheduled", "completed", "cancelled", "no_show"]
    notes: str | None = None
    created_at: datetime


# ---------------- chat / predict ----------------
class FollowUpAnswer(BaseModel):
    symptom: str
    answer: bool


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    session_id: str | None = None
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    follow_up_answer: FollowUpAnswer | None = Field(
        None, description="Optional structured answer to the last follow-up question"
    )


class PredictIn(BaseModel):
    symptoms: list[str] = Field(min_length=1, max_length=377)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)


class SymptomOut(BaseModel):
    name: str
    matched_from: str
    score: float


class PredictionOut(BaseModel):
    disease: str
    probability: float


class FollowUpOut(BaseModel):
    symptom: str
    question: str


class SourceOut(BaseModel):
    title: str
    url: str
    similarity: float


class RecommendedDoctor(BaseModel):
    id: uuid.UUID
    name: str
    specialty: str
    clinic_name: str | None = None
    lat: float | None = None
    lng: float | None = None
    fee_inr: int | None = None
    distance_km: float | None = None
    next_slot: datetime | None = None


class ChatResponse(BaseModel):
    session_id: str | None
    status: ChatStatusStr
    reply: str
    llm_provider: str
    symptoms: list[SymptomOut] = []
    all_symptoms_in_session: list[str] = []
    predictions: list[PredictionOut] = []
    specialty: str | None = None
    urgency: UrgencyStr | None = None
    follow_up: FollowUpOut | None = None
    sources: list[SourceOut] = []
    recommended_doctors: list[RecommendedDoctor] = []
    disclaimer: str


class SymptomList(BaseModel):
    items: list[str]


# ---------------- admin ----------------
class DoctorVerifyIn(BaseModel):
    verified: bool


class DoctorDateQuery(BaseModel):
    # The field is named "date", so the annotation must not use the bare name: with postponed
    # annotations pydantic would resolve it to this field's own default (None) and fail.
    date: _dt.date | None = None
