"""Password hashing (Argon2 via pwdlib), JWTs and auth cookies (P5.5)."""

from __future__ import annotations

import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from fastapi import Response
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.config import Settings

log = logging.getLogger(__name__)

ACCESS_COOKIE = "medlink_access"
REFRESH_COOKIE = "medlink_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"
ALGORITHM = "HS256"

_hasher = PasswordHash((Argon2Hasher(),))
# A fixed dummy hash so a login for an unknown e-mail costs the same time as a real one.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        _hasher.verify(password, _DUMMY_HASH)
        return False
    try:
        return _hasher.verify(password, password_hash)
    except Exception:  # malformed hash
        return False


@dataclass(frozen=True)
class TokenData:
    sub: uuid.UUID
    role: str
    type: Literal["access", "refresh"]
    jti: str
    exp: datetime


class TokenError(Exception):
    pass


class JWTCodec:
    def __init__(self, settings: Settings) -> None:
        secret = settings.jwt_secret
        if not secret:
            if settings.environment == "prod":
                raise RuntimeError("JWT_SECRET is required in production")
            log.warning("jwt_secret_missing_using_ephemeral")
            secret = secrets.token_urlsafe(48)
        self._secret = secret
        self.access_ttl = timedelta(minutes=settings.access_token_minutes)
        self.refresh_ttl = timedelta(days=settings.refresh_token_days)

    def encode(self, user_id: uuid.UUID, role: str, kind: Literal["access", "refresh"]) -> str:
        now = datetime.now(UTC)
        ttl = self.access_ttl if kind == "access" else self.refresh_ttl
        payload = {
            "sub": str(user_id),
            "role": role,
            "type": kind,
            "jti": uuid.uuid4().hex,
            "iat": int(now.timestamp()),
            "exp": int((now + ttl).timestamp()),
        }
        return jwt.encode(payload, self._secret, algorithm=ALGORITHM)

    def decode(self, token: str, expected: Literal["access", "refresh"]) -> TokenData:
        try:
            p = jwt.decode(token, self._secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]})
        except jwt.PyJWTError as e:
            raise TokenError(type(e).__name__) from None
        if p.get("type") != expected:
            raise TokenError("wrong token type")
        try:
            sub = uuid.UUID(p["sub"])
        except (ValueError, KeyError):
            raise TokenError("bad subject") from None
        return TokenData(
            sub=sub, role=str(p.get("role", "")), type=expected, jti=str(p.get("jti", "")),
            exp=datetime.fromtimestamp(p["exp"], UTC),
        )


def set_auth_cookies(response: Response, codec: JWTCodec, settings: Settings,
                     user_id: uuid.UUID, role: str) -> None:
    secure = settings.secure_cookies
    response.set_cookie(
        ACCESS_COOKIE, codec.encode(user_id, role, "access"),
        max_age=int(codec.access_ttl.total_seconds()), httponly=True, secure=secure,
        samesite="lax", path="/",
    )
    response.set_cookie(
        REFRESH_COOKIE, codec.encode(user_id, role, "refresh"),
        max_age=int(codec.refresh_ttl.total_seconds()), httponly=True, secure=secure,
        samesite="lax", path=REFRESH_COOKIE_PATH,
    )


def clear_auth_cookies(response: Response, settings: Settings) -> None:
    secure = settings.secure_cookies
    response.delete_cookie(ACCESS_COOKIE, path="/", httponly=True, secure=secure, samesite="lax")
    response.delete_cookie(
        REFRESH_COOKIE, path=REFRESH_COOKIE_PATH, httponly=True, secure=secure, samesite="lax"
    )
