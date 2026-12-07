"""P5.1 logging redaction, P5.15 field encryption, P5.5 hashing and JWTs."""

import io
import json
import logging
import uuid

import pytest
from cryptography.fernet import Fernet

from app.config import Settings
from app.crypto import FieldCipher
from app.logging_conf import JsonFormatter, RedactFilter
from app.security import JWTCodec, TokenError, hash_password, verify_password


def _logger():
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(JsonFormatter())
    h.addFilter(RedactFilter())
    lg = logging.getLogger("test.redact")
    lg.handlers[:] = [h]
    lg.propagate = False
    lg.setLevel(logging.INFO)
    return lg, buf


def test_sensitive_extras_and_tokens_are_redacted():
    lg, buf = _logger()
    tok = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.abcdefghijk"
    lg.info("event %s", tok, extra={"message_text": 1, "symptoms": ["fever"], "complaint": "secret",
                                     "status": "ok", "authorization": "Bearer abc"})
    out = json.loads(buf.getvalue())
    assert tok not in buf.getvalue()
    assert out["symptoms"] == "[redacted]" and out["complaint"] == "[redacted]"
    assert out["authorization"] == "[redacted]"
    assert out["status"] == "ok"


def test_exception_logs_type_only():
    lg, buf = _logger()
    try:
        raise ValueError("user said: my chest hurts")
    except ValueError:
        lg.exception("boom")
    assert "chest" not in buf.getvalue()
    assert json.loads(buf.getvalue())["exc_type"] == "ValueError"


def test_field_cipher_roundtrip_and_ciphertext():
    c = FieldCipher(Fernet.generate_key())
    token = c.encrypt("+91 98100 00000")
    assert b"98100" not in token
    assert c.decrypt(token) == "+91 98100 00000"
    assert c.encrypt(None) is None and c.decrypt(None) is None
    assert FieldCipher(Fernet.generate_key()).decrypt(token) is None  # wrong key


def test_prod_requires_keys():
    with pytest.raises(RuntimeError):
        FieldCipher("", allow_ephemeral=False)
    with pytest.raises(RuntimeError):
        JWTCodec(Settings(_env_file=None, environment="prod", jwt_secret=""))


def test_argon2_hashing():
    h = hash_password("correct horse battery")
    assert h.startswith("$argon2")
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong", h)
    assert not verify_password("x", None)


def test_jwt_types_and_expiry():
    codec = JWTCodec(Settings(_env_file=None, jwt_secret="t" * 40))
    uid = uuid.uuid4()
    a = codec.encode(uid, "patient", "access")
    r = codec.encode(uid, "patient", "refresh")
    assert codec.decode(a, "access").sub == uid
    with pytest.raises(TokenError):
        codec.decode(a, "refresh")
    with pytest.raises(TokenError):
        codec.decode(r, "access")
    assert codec.access_ttl.total_seconds() == 15 * 60
    assert codec.refresh_ttl.days == 7
    other = JWTCodec(Settings(_env_file=None, jwt_secret="u" * 40))
    with pytest.raises(TokenError):
        other.decode(a, "access")
