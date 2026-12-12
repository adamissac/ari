"""Daily Supabase watch: off by default, read-only, reports only what changed.

The reader is scripted in the job tests (no customer can grant read access yet, so there is no
real project to read). The Management API reader is checked against a local transport that
records each request, to pin that it only ever sends GETs with the bearer token.
"""

from __future__ import annotations

import json

import httpx
import pytest
import sqlalchemy as sa
from helpers import setup_project

from backend import worker
from backend.db import audit_events, supabase_watches, transaction
from backend.supabase_watch import (
    ManagementApiReader,
    Observation,
    check_project,
    diff,
    enqueue_daily,
)

REF = "abcdefghijklmnopqrst"


def obs(buckets=(), rls_off=(), lints=()) -> Observation:
    return Observation(frozenset(buckets), frozenset(rls_off), frozenset(lints))


def test_first_check_reports_what_is_already_exposed() -> None:
    got = diff(None, obs(["avatars"], ["public.notes"], ["rls_disabled_in_public:public.notes"]))
    assert [(d.kind, d.subject) for d in got] == [
        ("bucket_made_public", "avatars"),
        ("rls_turned_off", "public.notes"),
    ]
    assert "is public" in got[0].message and "is off" in got[1].message


def test_later_checks_report_only_new_exposure() -> None:
    before = obs(["avatars"], [], [])
    after = obs(["avatars", "invoices"], ["public.orders"], ["security_definer_view:public.v"])
    got = diff(before, after)
    assert [(d.kind, d.subject) for d in got] == [
        ("bucket_made_public", "invoices"),
        ("rls_turned_off", "public.orders"),
        ("new_advisor_lint", "security_definer_view:public.v"),
    ]
    assert "was made public" in got[0].message
    assert diff(after, after) == []
    assert diff(after, before) == []  # something closed is not an alert


def test_management_api_reader_only_sends_authenticated_gets() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/storage/buckets"):
            return httpx.Response(
                200,
                json=[{"name": "avatars", "public": True}, {"name": "private", "public": False}],
            )
        lints = [
            {"name": "rls_disabled_in_public", "level": "ERROR",
             "metadata": {"schema": "public", "name": "notes"}},
            {"name": "unindexed_foreign_keys", "level": "INFO",
             "metadata": {"schema": "public", "name": "x"}},
        ]  # fmt: skip
        return httpx.Response(200, json={"lints": lints})

    client = httpx.Client(
        base_url="https://api.supabase.com", transport=httpx.MockTransport(respond)
    )
    got = ManagementApiReader("read-only-token", client=client).read(REF)
    assert got == obs(["avatars"], ["public.notes"], ["rls_disabled_in_public:public.notes"])
    assert [r.method for r in seen] == ["GET", "GET"]
    assert [r.url.path for r in seen] == [
        f"/v1/projects/{REF}/storage/buckets",
        f"/v1/projects/{REF}/advisors/security",
    ]
    assert all(r.headers["authorization"] == "Bearer read-only-token" for r in seen)
    with pytest.raises(ValueError):
        ManagementApiReader("t", client=client).read("../../v1/organizations")


class Scripted:
    def __init__(self, *results: Observation | Exception) -> None:
        self.results = list(results)

    def read(self, project_ref: str) -> Observation:
        assert project_ref == REF
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _watched_project(client_factory) -> str:
    alice, bob = client_factory("alice"), client_factory("bob")
    pid = setup_project(alice, bob)["project"]
    with transaction() as conn:
        conn.execute(sa.insert(supabase_watches).values(project_id=pid, project_ref=REF))
    return pid


def _row(pid: str) -> dict:
    with transaction() as conn:
        return dict(
            conn.execute(sa.select(supabase_watches).where(supabase_watches.c.project_id == pid))
            .mappings()
            .one()
        )


def _exposures(pid: str) -> list[dict]:
    with transaction() as conn:
        rows = conn.execute(
            sa.select(audit_events.c.doc)
            .where(
                audit_events.c.project_id == pid,
                audit_events.c.doc["action"].astext == "supabase_watch.exposure",
            )
            .order_by(audit_events.c.seq)
        ).scalars()
        return [r["details"] for r in rows]


def test_off_by_default_and_queues_nothing(client_factory) -> None:
    pid = _watched_project(client_factory)
    assert check_project(pid, Scripted(obs(["avatars"]))) == {
        "skipped": "SUPABASE_WATCH_ENABLED is off"
    }
    with transaction() as conn:
        assert enqueue_daily(conn) == 0
    assert _row(pid)["last_status"] == "never_checked"


def test_without_granted_read_access_nothing_is_fetched(client_factory, settings_override) -> None:
    settings_override(supabase_watch_enabled="true")
    pid = _watched_project(client_factory)
    with transaction() as conn:
        assert enqueue_daily(conn) == 1
        assert enqueue_daily(conn) == 0  # one per project per day
    assert worker.drain(kinds=["supabase_watch"])
    row = _row(pid)
    assert row["last_status"] == "no_read_access" and row["observation"] is None
    assert _exposures(pid) == []


def test_checks_record_new_exposure_and_survive_a_failed_read(
    client_factory, settings_override
) -> None:
    settings_override(supabase_watch_enabled="true")
    pid = _watched_project(client_factory)
    first = obs(["avatars"], [], [])
    second = obs(["avatars", "invoices"], ["public.orders"], [])
    reader = Scripted(first, RuntimeError("503"), second, second)

    assert check_project(pid, reader) == {"drifts": ["bucket_made_public"], "first_check": True}
    assert check_project(pid, reader) == {"error": "RuntimeError"}
    failed = _row(pid)
    assert failed["last_status"] == "read_failed"
    assert Observation.from_json(failed["observation"]) == first  # the last good read is kept
    assert check_project(pid, reader)["drifts"] == ["bucket_made_public", "rls_turned_off"]
    assert check_project(pid, reader)["drifts"] == []
    assert _row(pid)["last_detail"] == "no new exposure"

    got = [(d["kind"], d["subject"], d["first_check"]) for d in _exposures(pid)]
    assert got == [
        ("bucket_made_public", "avatars", True),
        ("bucket_made_public", "invoices", False),
        ("rls_turned_off", "public.orders", False),
    ]
    assert "anyone with a file's URL" in _exposures(pid)[1]["message"]
    json.dumps(_exposures(pid))  # stored details are plain JSON
