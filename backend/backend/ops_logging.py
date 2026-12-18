"""Process-wide logging: one JSON object per line in staging/production, redacted.

`configure_logging()` installs a dictConfig the API, worker and CLI entrypoints
share. Every record passes through `backend.redaction.redact_text` before it is
emitted, so a credential that reaches a log call cannot reach the log stream.
LOG_FORMAT=text keeps the human format locally; auto resolves by APP_ENV.
"""

from __future__ import annotations

import json
import logging
import logging.config
import re
import traceback
from datetime import UTC, datetime
from typing import Any

from backend.redaction import _KV_KEY, redact_text
from backend.settings import get_settings

TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"

# Structured-field keys whose values are masked whole. The redaction module's key=value word
# (``password``, ``test_password``, ``api_key``, ``token``, ``secret``...) plus the header and
# credential names that only appear as keys. ``redact_text`` cannot catch these after the JSON
# is serialized: ``"password": "hunter2"`` is not a ``key=value`` fragment.
_MASK_KEY = re.compile(
    r"(?i)^(?:" + _KV_KEY + r"|\w*(?:authorization|cookie|credential|private_key)\w*)$"
)
MASKED = "[REDACTED]"


def _mask_fields(value: Any) -> Any:
    """Mask values under credential-like keys and redact every string, at any depth."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {
            k: (
                MASKED
                if isinstance(k, str) and _MASK_KEY.match(k) and _present(v)
                else _mask_fields(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [_mask_fields(v) for v in value]
    return value


def _present(v: Any) -> bool:
    # None stays None so "no token configured" still reads as such; everything else is masked,
    # numbers included (a numeric PIN is still a password).
    return v is not None


class RedactingTextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


class RedactingJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        request_id = getattr(record, "request_id", None)
        if request_id:
            payload["request_id"] = request_id
        # Structured fields: log.info("...", extra={"event": "fix.state", "fields": {...}}).
        event = getattr(record, "event", None)
        if event:
            payload["event"] = event
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            masked = _mask_fields(fields)
            payload.update({k: v for k, v in masked.items() if k not in payload})
        if record.exc_info:
            payload["exc"] = "".join(traceback.format_exception(*record.exc_info)).rstrip()
        return redact_text(json.dumps(payload, default=str))


def configure_logging() -> str:
    """Install handlers per LOG_FORMAT/LOG_LEVEL. Returns the format in effect."""
    settings = get_settings()
    fmt = settings.resolved_log_format
    formatter = (
        "backend.ops_logging.RedactingJsonFormatter"
        if fmt == "json"
        else "backend.ops_logging.RedactingTextFormatter"
    )
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "redact": {"()": formatter, "format": TEXT_FORMAT},
            },
            "handlers": {
                "stdout": {
                    "class": "logging.StreamHandler",
                    "formatter": "redact",
                    "stream": "ext://sys.stderr",
                }
            },
            "root": {"level": settings.log_level.upper(), "handlers": ["stdout"]},
            "loggers": {
                # Uvicorn installs its own handlers when it manages logging; we run it
                # with log_config=None so its records propagate here instead.
                "uvicorn": {"handlers": ["stdout"], "propagate": False},
                "uvicorn.error": {"handlers": ["stdout"], "propagate": False},
                "uvicorn.access": {"handlers": ["stdout"], "propagate": False},
            },
        }
    )
    return fmt
