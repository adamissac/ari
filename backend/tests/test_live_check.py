"""Live check as a product feature: the API, the worker job and its boundaries.

The deployed site is the sample app served by its local stand-in (real Postgres policies on a
throwaway database), on loopback, which only the test settings allow.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from helpers import add_member
from test_vibe_demo import SAMPLE, _drop, _stand_in, _throwaway_db

from backend import live_check, worker
from backend.db import audit_events, jobs, live_checks, transaction

ON = {"feature_flags": "live_check", "live_check_allow_loopback": "true"}


@pytest.fixture
def site():
    ls = _stand_in()
    name, dsn = _throwaway_db()
    running = ls.start(dsn, SAMPLE)
    running.serve_token(None)  # until the owner puts Ari's token there
    try:
        yield ls, running
    finally:
        running.stop()
        _drop(name)


@pytest.fixture
def owner(client_factory):
    alice = client_factory("alice")
    pid = alice.post("/api/v1/projects", json={"name": "vibe-notes"}).json()["id"]
    return alice, pid


def _url(pid: str, tail: str = "") -> str:
    return f"/api/v1/projects/{pid}/live-check{tail}"


def test_off_by_default(owner) -> None:
    alice, pid = owner
    assert alice.get(_url(pid)).json() == {"enabled": False}
    for tail, body in (
        ("/site", {"site_url": "https://x.example"}),
        ("/site/verify", {}),
        ("/test-account", {}),
        ("/runs", {}),
    ):
        assert alice.post(_url(pid, tail), json=body).status_code == 404


def test_site_addresses_are_checked(owner, settings_override) -> None:
    alice, pid = owner
    settings_override(feature_flags="live_check")
    for bad, words in (
        ("http://myapp.example", "https"),
        ("http://127.0.0.1:3000", "https"),
        ("https://localhost:3000", "localhost"),
        ("https://user:pw@myapp.example", "password"),
        ("myapp", "full address"),
    ):
        r = alice.post(_url(pid, "/site"), json={"site_url": bad})
        assert r.status_code == 422 and words in r.json()["error"]["message"], (bad, r.json())
    r = alice.post(_url(pid, "/site"), json={"site_url": "myapp.example/path"})
    assert r.status_code == 200
    s = r.json()["site"]
    assert s["origin"] == "https://myapp.example" and not s["verified"]
    assert s["token"].startswith("ari-verify-")
    # Same site keeps its token; a different one gets a new token and must verify again.
    same = alice.post(_url(pid, "/site"), json={"site_url": "https://myapp.example/"}).json()
    assert same["site"]["token"] == s["token"]
    moved = alice.post(_url(pid, "/site"), json={"site_url": "https://other.example"}).json()
    assert moved["site"]["token"] != s["token"]


def test_only_owners_change_it(owner, client_factory, settings_override) -> None:
    alice, pid = owner
    settings_override(feature_flags="live_check")
    viewer = client_factory("victor")
    add_member(alice.me["memberships"][0]["organization"]["id"], viewer.me["user"]["id"], "viewer")
    alice.post(_url(pid, "/site"), json={"site_url": "https://myapp.example"})
    assert (
        viewer.post(_url(pid, "/site"), json={"site_url": "https://evil.example"}).status_code
        == 403
    )
    assert viewer.post(_url(pid, "/runs"), json={}).status_code == 403
    seen = viewer.get(_url(pid)).json()
    assert seen["site"]["origin"] == "https://myapp.example" and seen["site"]["token"] is None
    stranger = client_factory("mallory")
    assert stranger.get(_url(pid)).status_code == 404


def test_from_verification_to_a_live_report(owner, site, settings_override) -> None:
    alice, pid = owner
    ls, running = site
    settings_override(**ON, control_secret_key=Fernet.generate_key().decode())

    token = alice.post(_url(pid, "/site"), json={"site_url": running.site_url}).json()["site"][
        "token"
    ]
    # Not there yet: a plain reason, nothing else fetched.
    r = alice.post(_url(pid, "/site/verify"))
    assert r.status_code == 422
    assert (
        "/.well-known/ari-verification.txt did not contain this project's token"
        in r.json()["error"]["message"]
    )
    assert alice.post(_url(pid, "/runs"), json={}).status_code == 422  # unverified: no run

    running.serve_token("someone-elses-token-000000")
    assert alice.post(_url(pid, "/site/verify")).status_code == 422
    running.serve_token(token)
    verified = alice.post(_url(pid, "/site/verify")).json()
    assert verified["site"]["verified"] is True

    # Test accounts: never a real user.
    real = alice.post(
        _url(pid, "/test-account"),
        json={"email": "maya.chen@example.com", "confirm_test_account": True},
    )
    assert real.status_code == 422 and "ari-test" in real.json()["error"]["message"]
    unconfirmed = alice.post(_url(pid, "/test-account"), json={"email": ls.PEOPLE[0].email})
    assert unconfirmed.status_code == 422
    ok = alice.post(
        _url(pid, "/test-account"), json={"email": ls.PEOPLE[0].email, "confirm_test_account": True}
    )
    assert ok.json()["site"]["test_email"] == ls.PEOPLE[0].email

    # Run with the test account; writes stay off unless asked for.
    password = ls.PEOPLE[0].password
    r = alice.post(_url(pid, "/runs"), json={"test_password": password})
    assert r.status_code == 202
    check_id = r.json()["id"]
    with transaction() as conn:
        stored = conn.execute(
            sa.select(live_checks.c.test_secret).where(live_checks.c.id == check_id)
        ).scalar_one()
        payloads = [
            p for (p,) in conn.execute(sa.select(jobs.c.payload).where(jobs.c.kind == "live_check"))
        ]
    assert stored is not None and password.encode() not in stored  # encrypted at rest
    assert all(password not in str(p) for p in payloads)  # never in a job payload

    worker.drain(kinds=["live_check"])
    state = alice.get(_url(pid)).json()
    check = state["checks"][0]
    assert check["state"] == "completed", check
    report = check["report"]
    assert report["headline"].startswith(
        "A stranger could read 3 users' emails from public.profiles"
    )
    tables = {t["table"]: t for t in report["tables"]}
    assert tables["notes"]["stranger_rows"] == 6 and tables["notes"]["user_other_rows"] == 4
    assert tables["notes"]["stranger_write"] == "not tried"
    assert "maya" not in str(report)  # samples redacted
    with transaction() as conn:
        wiped = conn.execute(
            sa.select(live_checks.c.test_secret).where(live_checks.c.id == check_id)
        ).scalar_one()
        actions = [a for (a,) in conn.execute(sa.select(audit_events.c.doc["action"].astext))]
    assert wiped is None
    assert {
        "live_check.site_set",
        "live_check.site_verified",
        "live_check.test_account",
        "live_check.requested",
        "live_check.completed",
    } <= set(actions)

    # Token taken down: the next run stops before reading anything.
    running.serve_token(None)
    alice.post(_url(pid, "/runs"), json={})
    worker.drain(kinds=["live_check"])
    failed = alice.get(_url(pid)).json()["checks"][0]
    assert (
        failed["state"] == "failed"
        and "verification file is no longer on your site" in failed["error"]
    )


def test_a_test_password_needs_an_encryption_key(owner, site, settings_override) -> None:
    alice, pid = owner
    ls, running = site
    settings_override(**ON)
    token = alice.post(_url(pid, "/site"), json={"site_url": running.site_url}).json()["site"][
        "token"
    ]
    running.serve_token(token)
    alice.post(_url(pid, "/site/verify"))
    alice.post(
        _url(pid, "/test-account"), json={"email": ls.PEOPLE[0].email, "confirm_test_account": True}
    )
    r = alice.post(_url(pid, "/runs"), json={"test_password": "x"})
    assert r.status_code == 422 and "CONTROL_SECRET_KEY" in r.json()["error"]["message"]
    assert alice.get(_url(pid)).json()["can_store_test_password"] is False
    # Without the password the stranger check still runs, with no-op writes when asked.
    assert alice.post(_url(pid, "/runs"), json={"try_writes": True}).status_code == 202
    worker.drain(kinds=["live_check"])
    check = alice.get(_url(pid)).json()["checks"][0]
    assert check["state"] == "completed" and check["with_test_account"] is False
    notes = next(t for t in check["report"]["tables"] if t["table"] == "notes")
    assert notes["stranger_write"] == "changed" and notes["user_other_rows"] is None


def test_loopback_is_never_allowed_outside_dev_and_test(settings_override) -> None:
    settings_override(**ON, app_env="production")
    assert live_check.allow_loopback() is False
    with pytest.raises(live_check.LiveCheckError):
        live_check.normalize_site("http://127.0.0.1:3000")


def test_run_limit(owner, settings_override, monkeypatch) -> None:
    alice, pid = owner
    settings_override(feature_flags="live_check")
    alice.post(_url(pid, "/site"), json={"site_url": "https://myapp.example"})
    monkeypatch.setattr(live_check, "check_token", lambda origin, token: None)
    assert alice.post(_url(pid, "/site/verify")).status_code == 200
    for _ in range(live_check.RUNS_PER_HOUR):
        assert alice.post(_url(pid, "/runs"), json={}).status_code == 202
    r = alice.post(_url(pid, "/runs"), json={})
    assert r.status_code == 422 and "an hour" in r.json()["error"]["message"]


def _verified_run(alice, pid, monkeypatch, **body) -> str:
    alice.post(_url(pid, "/site"), json={"site_url": "https://myapp.example"})
    monkeypatch.setattr(live_check, "check_token", lambda origin, token: None)
    assert alice.post(_url(pid, "/site/verify")).status_code == 200
    if body.get("test_password"):
        r = alice.post(
            _url(pid, "/test-account"),
            json={"email": "dev+ari-test@myapp.example", "confirm_test_account": True},
        )
        assert r.status_code == 200, r.json()
    r = alice.post(_url(pid, "/runs"), json=body)
    assert r.status_code == 202, r.json()
    return r.json()["id"]


def _run_row(check_id: str):
    with transaction() as conn:
        return (
            conn.execute(sa.select(live_checks).where(live_checks.c.id == check_id))
            .mappings()
            .one()
        )


def test_a_rotated_key_fails_the_run_instead_of_leaving_it_running(
    owner, settings_override, monkeypatch, caplog
) -> None:
    alice, pid = owner
    settings_override(feature_flags="live_check", control_secret_key=Fernet.generate_key().decode())
    check_id = _verified_run(alice, pid, monkeypatch, test_password="pw-for-ari-test")
    # CONTROL_SECRET_KEY rotated between the request and the run: unseal raises InvalidToken.
    settings_override(feature_flags="live_check", control_secret_key=Fernet.generate_key().decode())
    with caplog.at_level("ERROR", logger="backend.live_check"):
        assert live_check.run_check(check_id) == {"failed": "unexpected"}
    row = _run_row(check_id)
    assert row["state"] == "failed" and row["finished_at"] is not None
    assert "unexpected error" in row["error"] and "InvalidToken" not in row["error"]
    assert row["test_secret"] is None
    assert any(check_id in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("exc", [KeyError("anon_key"), ValueError("Expecting value")])
def test_any_unexpected_error_fails_the_run(owner, settings_override, monkeypatch, exc) -> None:
    alice, pid = owner
    settings_override(feature_flags="live_check")
    check_id = _verified_run(alice, pid, monkeypatch)
    real = live_check._ls()

    def boom(*args, **kwargs):
        raise exc

    monkeypatch.setattr(real, "guarded_client", boom)
    worker.drain(kinds=["live_check"])
    row = _run_row(check_id)
    assert row["state"] == "failed" and "unexpected error" in row["error"], dict(row)
    seen = alice.get(_url(pid)).json()["checks"][0]
    assert seen["state"] == "failed" and seen["finished_at"] is not None


def test_no_supabase_in_the_javascript_keeps_its_plain_message(
    owner, settings_override, monkeypatch
) -> None:
    alice, pid = owner
    settings_override(feature_flags="live_check")
    check_id = _verified_run(alice, pid, monkeypatch)

    def nothing(*args, **kwargs):
        raise LookupError("no Supabase URL and public key found")

    monkeypatch.setattr(live_check._ls(), "guarded_client", nothing)
    assert live_check.run_check(check_id) == {"failed": "no supabase"}
    assert "found no Supabase address" in _run_row(check_id)["error"]


def test_a_run_whose_password_was_swept_fails_instead_of_running_without_it(
    owner, settings_override, monkeypatch
) -> None:
    from backend import maintenance

    alice, pid = owner
    settings_override(feature_flags="live_check", control_secret_key=Fernet.generate_key().decode())
    check_id = _verified_run(alice, pid, monkeypatch, test_password="pw-for-ari-test")
    with transaction() as conn:
        conn.execute(
            sa.update(live_checks)
            .where(live_checks.c.id == check_id)
            .values(created_at=live_checks.c.created_at - sa.text("interval '31 minutes'"))
        )
    assert maintenance.wipe_stale_live_check_secrets() == 1

    def must_not_connect(*args, **kwargs):
        raise AssertionError("no request may be sent")

    monkeypatch.setattr(live_check._ls(), "guarded_client", must_not_connect)
    assert live_check.run_check(check_id) == {"failed": "password expired"}
    row = _run_row(check_id)
    assert row["state"] == "failed" and "deleted the test password" in row["error"]
