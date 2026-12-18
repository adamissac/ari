"""Structured logging: JSON lines, redacted secrets, text fallback in dev."""

from __future__ import annotations

import json
import logging

from backend.ops_logging import RedactingJsonFormatter, RedactingTextFormatter


def _record(msg: str, *args: object) -> logging.LogRecord:
    return logging.LogRecord("t", logging.INFO, __file__, 1, msg, args, None)


def test_json_formatter_emits_parseable_line() -> None:
    out = RedactingJsonFormatter().format(_record("job %s succeeded", "job_9"))
    payload = json.loads(out)
    assert payload["level"] == "info" and payload["msg"] == "job job_9 succeeded"


def test_json_formatter_redacts_secrets() -> None:
    out = RedactingJsonFormatter().format(_record("key sk-ant-abcdefghijklmnop leaked"))
    assert "sk-ant" not in out
    assert "[REDACTED:anthropic_key]" in out


def test_text_formatter_also_redacts() -> None:
    out = RedactingTextFormatter("%(message)s").format(_record("bearer abcdefghijklmnop1234"))
    assert "abcdefghijklmnop1234" not in out


def test_resolved_log_format(settings_override) -> None:
    from backend.settings import get_settings

    settings_override(LOG_FORMAT="json")
    assert get_settings().resolved_log_format == "json"
    settings_override(LOG_FORMAT="auto", APP_ENV="production")
    assert get_settings().resolved_log_format == "json"
    settings_override(LOG_FORMAT="auto", APP_ENV="development")
    assert get_settings().resolved_log_format == "text"


def _fields_record(fields: dict[str, object]) -> logging.LogRecord:
    record = _record("fix.state")
    record.event = "fix.state"
    record.fields = fields
    return record


def test_json_formatter_masks_secret_fields_and_keeps_the_rest() -> None:
    secrets = {
        "password": "hunter2-plain",
        "test_password": "tp-0000-secret",
        "token": "tok-plain-value",
        "api_key": "ak-plain-value",
        "secret": "s3cr3t-plain",
        "authorization": "Basic dXNlcjpwYXNz",
        "Authorization": "Token plain-auth-value",
        "client_secret": "cs-plain-value",
        "pin_password": 4242,
    }
    keep = {"check_id": "lck_01ABC", "state": "running", "kind": "rls_disabled", "n": 3}
    out = RedactingJsonFormatter().format(_fields_record({**secrets, **keep}))
    payload = json.loads(out)
    for key, value in secrets.items():
        assert payload[key] == "[REDACTED]", key
        assert str(value) not in out, key
    for key, value in keep.items():
        assert payload[key] == value, key
    assert payload["event"] == "fix.state"


def test_json_formatter_masks_nested_fields_and_redacts_every_string() -> None:
    fields = {
        "request": {"headers": {"authorization": "x-plain-1"}, "body": {"password": "x-plain-2"}},
        "attempts": [{"token": "x-plain-3", "state": "failed"}],
        "note": "used sk-ant-abcdefghijklmnop then password=x-plain-4",
        "token": None,  # absence stays visible
    }
    out = RedactingJsonFormatter().format(_fields_record(fields))
    for leaked in ("x-plain-1", "x-plain-2", "x-plain-3", "x-plain-4", "sk-ant-abcdef"):
        assert leaked not in out, leaked
    payload = json.loads(out)
    assert payload["attempts"][0]["state"] == "failed"
    assert payload["token"] is None
    assert payload["request"]["headers"]["authorization"] == "[REDACTED]"


def test_fields_cannot_overwrite_core_keys() -> None:
    payload = json.loads(RedactingJsonFormatter().format(_fields_record({"level": "x"})))
    assert payload["level"] == "info"
