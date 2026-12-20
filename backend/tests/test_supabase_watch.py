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


@pytest.mark.parametrize(
    ("buckets", "lints"),
    [
        ([{"name": "avatars"}], []),
        ([{"name": "avatars", "public": "false"}], []),
        ([{"public": True}], []),
        ([{"name": "invoices", "public": True}, None], []),
        ([], [None]),
        ([], [{"name": "missing_level"}]),
        ([], [{"level": "WARN", "name": " "}]),
        (
            [],
            [
                {
                    "level": "ERROR",
                    "name": "rls_disabled_in_public",
                    "metadata": {"schema": "public"},
                }
            ],
        ),
    ],
)
def test_partial_response_preserves_evidence_and_avoids_duplicate_alerts(
    client_factory, settings_override, buckets: list, lints: list
) -> None:
    settings_override(supabase_watch_enabled="true")
    pid = _watched_project(client_factory)
    baseline = obs(["avatars"], ["public.notes"], ["rls_disabled_in_public:public.notes"])
    check_project(pid, Scripted(baseline))
    before = _row(pid)
    alerts = _exposures(pid)

    def respond(request: httpx.Request) -> httpx.Response:
        data = buckets if request.url.path.endswith("/storage/buckets") else {"lints": lints}
        return httpx.Response(200, json=data)

    with httpx.Client(
        base_url="https://example.invalid", transport=httpx.MockTransport(respond)
    ) as client:
        result = check_project(pid, ManagementApiReader("fixture", client=client))
    assert result == {"error": "ValueError"}
    failed = _row(pid)
    assert failed["last_status"] == "read_failed"
    assert failed["observation"] == before["observation"]
    assert failed["observed_at"] == before["observed_at"]
    assert check_project(pid, Scripted(baseline))["drifts"] == []
    assert _exposures(pid) == alerts


def test_reader_accepts_empty_results_and_public_bucket_id() -> None:
    responses = iter([[], {"lints": []}, [{"id": "avatars", "public": True}], {"lints": []}])

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=next(responses))

    with httpx.Client(
        base_url="https://example.invalid", transport=httpx.MockTransport(respond)
    ) as client:
        reader = ManagementApiReader("fixture", client=client)
        assert reader.read(REF) == obs()
        assert reader.read(REF) == obs(["avatars"])


def test_missing_rls_does_not_prove_access_or_hide_distinct_warnings() -> None:
    current = obs(
        rls_off=["public.notes"],
        lints=["rls_disabled_in_public:public.notes", "other_warning:public.notes"],
    )
    rls, warning = diff(None, current)
    assert "table permissions" in rls.message and "did not test access" in rls.message
    assert warning.subject == "other_warning:public.notes"
    assert diff(obs(rls_off=["public.notes"]), current) == [warning]


@pytest.mark.parametrize("late", [obs(), obs(["invoices"]), RuntimeError("outage")])
def test_late_response_cannot_replace_newer_evidence(client_factory, settings_override, late):
    settings_override(supabase_watch_enabled="true")
    pid = _watched_project(client_factory)
    newest = obs(["invoices"])

    class Delayed:
        def read(self, ref: str) -> Observation:
            assert check_project(pid, Scripted(newest))["first_check"]
            self.saved = _row(pid)
            return Scripted(late).read(ref)

    delayed = Delayed()
    assert check_project(pid, delayed) == {"skipped": "newer observation"}
    assert _row(pid) == delayed.saved
    assert [d["subject"] for d in _exposures(pid)] == ["invoices"]


def test_overlapping_checks_compare_with_last_committed_result(client_factory, settings_override):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    settings_override(supabase_watch_enabled="true")
    pid = _watched_project(client_factory)
    started, finish = Event(), Event()

    class First:
        def read(self, ref: str) -> Observation:
            started.set()
            assert finish.wait(10)
            return obs(["invoices"])

    with ThreadPoolExecutor(max_workers=1) as pool:
        older = pool.submit(check_project, pid, First())
        assert started.wait(10)

        class Second:
            def read(self, ref: str) -> Observation:
                finish.set()
                assert older.result(timeout=10)["first_check"]
                return obs(["invoices", "receipts"])

        result = check_project(pid, Second())
    assert result == {"first_check": False, "drifts": ["bucket_made_public"]}
    assert [d["subject"] for d in _exposures(pid)] == ["invoices", "receipts"]


def test_quiet_checks_skip_alert_lookup(client_factory, settings_override, monkeypatch) -> None:
    settings_override(supabase_watch_enabled="true")
    pid = _watched_project(client_factory)

    def unexpected_lookup(*args):
        pytest.fail("No organization lookup needed without new evidence")

    monkeypatch.setattr("backend.supabase_watch.project_org", unexpected_lookup)
    reader = Scripted(obs(), obs())
    assert check_project(pid, reader) == {"drifts": [], "first_check": True}
    assert check_project(pid, reader) == {"drifts": [], "first_check": False}
    assert _row(pid)["last_status"] == "checked"
    assert _exposures(pid) == []


def test_recovery_is_recorded_once_per_subject_across_quiet_checks(
    client_factory, settings_override
):
    settings_override(supabase_watch_enabled="true")
    pid = _watched_project(client_factory)
    exposed = obs(
        ["receipts"],
        ["public.notes"],
        ["rls_disabled_in_public:public.notes", "other:public.notes"],
    )
    reader = Scripted(exposed, obs(["pictures"]), obs(["pictures"]))
    for _ in range(3):
        check_project(pid, reader)
    with transaction() as conn:
        events = conn.scalars(
            sa.select(audit_events.c.doc).where(
                audit_events.c.project_id == pid,
                audit_events.c.doc["action"].astext == "supabase_watch.cleared",
            )
        ).all()
    assert sorted(e["details"]["subject"] for e in events) == [
        "other:public.notes",
        "public.notes",
        "receipts",
    ]
    change = _row(pid)["observation"]["last_change"]
    assert change["added"] == 1 and change["cleared"] == 3


@pytest.mark.parametrize("bad", [None, "files", [False], [{}], ["   "]])
def test_invalid_bucket_list_never_counts_as_an_empty_check(bad):
    assert Observation.from_json({**obs().to_json(), "public_buckets": bad}) is None


def test_recover_from_partial_snapshot_without_repeating_stale_history(
    client_factory, settings_override
):
    settings_override(supabase_watch_enabled="true")
    pid = _watched_project(client_factory)
    with transaction() as conn:
        conn.execute(
            sa.update(supabase_watches)
            .where(supabase_watches.c.project_id == pid)
            .values(observation={"public_buckets": ["old"], "last_change": {"messages": ["old"]}})
        )
    assert check_project(pid, Scripted(obs())) == {"drifts": [], "first_check": True}
    assert _row(pid)["observation"] == obs().to_json()
    assert _exposures(pid) == []
