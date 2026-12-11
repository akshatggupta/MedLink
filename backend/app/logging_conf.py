"""Structured JSON logging (P5.1).

Rule: logs never contain message bodies, symptoms, disease names or tokens. Code logs only
event names and non-identifying fields (status, durations, counts). As a second line of
defence, ``RedactFilter`` drops any extra field whose name suggests user content and masks
anything that looks like a JWT or a bearer token.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime

SENSITIVE_KEYS = frozenset(
    {
        "message", "text", "complaint", "symptoms", "phrases", "predictions", "disease",
        "password", "token", "access_token", "refresh_token", "authorization", "cookie",
        "email", "phone", "notes", "reply", "body",
    }
)
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")
_STD_ATTRS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}


def scrub(value: str) -> str:
    value = _JWT_RE.sub("[redacted-jwt]", value)
    return _BEARER_RE.sub("Bearer [redacted]", value)


class RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for key in list(vars(record)):
            if key not in _STD_ATTRS and key.lower() in SENSITIVE_KEYS:
                setattr(record, key, "[redacted]")
        if isinstance(record.msg, str):
            record.msg = scrub(record.msg)
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": scrub(record.getMessage()),
        }
        for key, val in vars(record).items():
            if key in _STD_ATTRS or key.startswith("_"):
                continue
            out[key] = val if isinstance(val, int | float | bool | type(None)) else scrub(str(val))
        if record.exc_info:
            # exception type only: tracebacks can carry local values (user text)
            out["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(out, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactFilter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # uvicorn's access log prints the request line only (no bodies); route it through JSON too
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers[:] = []
        lg.propagate = True
    # httpx logs full URLs at INFO (could include tokens in query strings)
    logging.getLogger("httpx").setLevel(logging.WARNING)
