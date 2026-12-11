"""FastAPI dependencies: settings, Redis, current user, role checks (P5.6)."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import get_session
from app.models import Role, User
from app.security import ACCESS_COOKIE, JWTCodec, TokenError


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


def get_codec(request: Request) -> JWTCodec:
    return request.app.state.jwt


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
RedisDep = Annotated[Redis, Depends(get_redis)]
CodecDep = Annotated[JWTCodec, Depends(get_codec)]


def _token_from(request: Request) -> str | None:
    tok = request.cookies.get(ACCESS_COOKIE)
    if tok:
        return tok
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


async def optional_user(request: Request, db: SessionDep, codec: CodecDep) -> User | None:
    tok = _token_from(request)
    if not tok:
        return None
    try:
        data = codec.decode(tok, "access")
    except TokenError:
        return None
    user = await db.get(User, data.sub)
    if user is None or user.deleted_at is not None:
        return None
    return user


async def current_user(user: Annotated[User | None, Depends(optional_user)]) -> User:
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Not signed in", headers={"WWW-Authenticate": "Bearer"}
        )
    return user


def require_role(*roles: Role):
    async def dep(user: Annotated[User, Depends(current_user)]) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed for this role")
        return user

    return dep


require_patient = require_role(Role.patient)
require_doctor = require_role(Role.doctor)
require_admin = require_role(Role.admin)

UserDep = Annotated[User, Depends(current_user)]
OptionalUserDep = Annotated[User | None, Depends(optional_user)]
PatientDep = Annotated[User, Depends(require_patient)]
DoctorUserDep = Annotated[User, Depends(require_doctor)]
AdminDep = Annotated[User, Depends(require_admin)]
