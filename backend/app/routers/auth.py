"""Register, login, refresh, logout (P5.5). JWTs live in httpOnly SameSite=Lax cookies."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response, status
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.crypto import get_cipher
from app.deps import CodecDep, RedisDep, SessionDep, SettingsDep
from app.models import AuditLog, Doctor, Role, Specialty, User
from app.rate_limit import client_ip, enforce, reset
from app.schemas import LoginIn, OkOut, RegisterIn, UserOut
from app.security import (
    REFRESH_COOKIE,
    TokenError,
    clear_auth_cookies,
    hash_password,
    set_auth_cookies,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])
DEFAULT_DOCTOR_SPECIALTY = "General Physician"


def user_out(u: User, doctor_id=None) -> UserOut:
    return UserOut(
        id=u.id, email=u.email, name=u.name, role=u.role.value,
        phone=get_cipher().decrypt(u.phone_enc), consent_at=u.consent_at,
        consent_version=u.consent_version, created_at=u.created_at, doctor_id=doctor_id,
    )


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterIn, response: Response, db: SessionDep, settings: SettingsDep,
                   codec: CodecDep) -> UserOut:
    """Create a patient or doctor account. ``consent`` must be true; its time and the notice
    version are stored. Self-registered doctors start unverified and are hidden from search
    until an admin verifies them (decision D9)."""
    email = body.email.strip().lower()
    exists = await db.scalar(select(User.id).where(func.lower(User.email) == email))
    if exists:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this e-mail already exists")
    user = User(
        email=email, password_hash=hash_password(body.password), name=body.name.strip(),
        role=Role(body.role), consent_at=datetime.now(UTC), consent_version=settings.consent_version,
    )
    db.add(user)
    doctor_id = None
    try:
        await db.flush()
        if user.role == Role.doctor:
            spec_name = body.specialty or DEFAULT_DOCTOR_SPECIALTY
            spec = await db.scalar(select(Specialty).where(func.lower(Specialty.name) == spec_name.lower()))
            if spec is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown specialty")
            doc = Doctor(user_id=user.id, name=user.name, specialty_id=spec.id, verified=False)
            db.add(doc)
            await db.flush()
            doctor_id = doc.id
        db.add(AuditLog(actor_id=user.id, action="user.register", entity="user", entity_id=str(user.id)))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this e-mail already exists") from None
    await db.refresh(user)
    set_auth_cookies(response, codec, settings, user.id, user.role.value)
    return user_out(user, doctor_id)


@router.post("/login", response_model=UserOut)
async def login(body: LoginIn, request: Request, response: Response, db: SessionDep,
                settings: SettingsDep, codec: CodecDep, redis: RedisDep) -> UserOut:
    """Rate-limited per client IP + e-mail (Redis, hashed keys)."""
    email = body.email.strip().lower()
    ident = f"{client_ip(request)}|{email}"
    await enforce(redis, "login", ident, settings.login_rate_limit, settings.login_rate_window_seconds)
    user = await db.scalar(select(User).where(func.lower(User.email) == email))
    if user is None or user.deleted_at is not None or not verify_password(
        body.password, user.password_hash if user else None
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong e-mail or password")
    await reset(redis, "login", ident)
    doctor_id = await db.scalar(select(Doctor.id).where(Doctor.user_id == user.id))
    set_auth_cookies(response, codec, settings, user.id, user.role.value)
    return user_out(user, doctor_id)


async def _deny(redis, jti: str, ttl_s: int) -> None:
    try:
        await redis.set(f"auth:deny:{jti}", "1", ex=max(ttl_s, 1))
    except RedisError:
        pass


async def _denied(redis, jti: str) -> bool:
    try:
        return bool(await redis.exists(f"auth:deny:{jti}"))
    except RedisError:
        return False


@router.post("/refresh", response_model=UserOut)
async def refresh(request: Request, response: Response, db: SessionDep, settings: SettingsDep,
                  codec: CodecDep, redis: RedisDep) -> UserOut:
    """Rotate tokens: the old refresh token is deny-listed until it expires."""
    tok = request.cookies.get(REFRESH_COOKIE)
    if not tok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "No refresh token")
    try:
        data = codec.decode(tok, "refresh")
    except TokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token") from None
    if await _denied(redis, data.jti):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token revoked")
    user = await db.get(User, data.sub)
    if user is None or user.deleted_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account not found")
    await _deny(redis, data.jti, int((data.exp - datetime.now(UTC)).total_seconds()))
    doctor_id = await db.scalar(select(Doctor.id).where(Doctor.user_id == user.id))
    set_auth_cookies(response, codec, settings, user.id, user.role.value)
    return user_out(user, doctor_id)


@router.post("/logout", response_model=OkOut)
async def logout(request: Request, response: Response, settings: SettingsDep, codec: CodecDep,
                 redis: RedisDep) -> OkOut:
    tok = request.cookies.get(REFRESH_COOKIE)
    if tok:
        try:
            data = codec.decode(tok, "refresh")
            await _deny(redis, data.jti, int((data.exp - datetime.now(UTC)).total_seconds()))
        except TokenError:
            pass
    clear_auth_cookies(response, settings)
    return OkOut()
