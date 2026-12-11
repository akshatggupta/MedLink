"""Application-level field encryption for ``phone_enc`` and ``notes_enc`` (P5.15, P7.7).

Fernet (AES-128-CBC + HMAC-SHA256) with the key from FIELD_ENCRYPTION_KEY. In dev/test an
ephemeral key is generated when none is set (data then becomes unreadable after a restart —
acceptable for fictitious data); in prod a missing key is a startup error.
"""

from __future__ import annotations

import logging

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger(__name__)


class FieldCipher:
    def __init__(self, key: str | bytes | None, *, allow_ephemeral: bool = True) -> None:
        if not key:
            if not allow_ephemeral:
                raise RuntimeError("FIELD_ENCRYPTION_KEY is required in production")
            log.warning("field_encryption_key_missing_using_ephemeral")
            key = Fernet.generate_key()
        self._f = Fernet(key if isinstance(key, bytes) else key.encode())

    def encrypt(self, value: str | None) -> bytes | None:
        if value is None or value == "":
            return None
        return self._f.encrypt(value.encode("utf-8"))

    def decrypt(self, token: bytes | None) -> str | None:
        if token is None:
            return None
        try:
            return self._f.decrypt(bytes(token)).decode("utf-8")
        except InvalidToken:
            log.warning("field_decrypt_failed")
            return None


_cipher: FieldCipher | None = None


def get_cipher() -> FieldCipher:
    global _cipher
    if _cipher is None:
        from app.config import get_settings

        s = get_settings()
        _cipher = FieldCipher(s.field_encryption_key, allow_ephemeral=s.environment != "prod")
    return _cipher


def set_cipher(cipher: FieldCipher | None) -> None:
    global _cipher
    _cipher = cipher
