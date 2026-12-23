"""Ari API, disposable Postgres and job worker. All provider I/O stays local."""

import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from helpers import add_member

from backend import jobs, worker
from backend import supabase_provider as provider
from backend import supabase_watch as watch
from backend.db import jobs as job_table
from backend.db import memberships, supabase_grants, supabase_watches, transaction
from shared.base import utcnow

REF = "a" * 20
CALLBACK = "/api/v1/supabase/callback"


@pytest.fixture
def connection(client_factory, settings_override, tmp_path, monkeypatch):
    monkeypatch.setattr(worker.alerts, "send_alert", lambda *_args, **_kwargs: None)
    tmp_path.chmod(0o700)
    settings_override(
        supabase_watch_enabled="true",
        supabase_grant_dir=str(tmp_path),
        supabase_grant_key=Fernet.generate_key().decode(),
        supabase_oauth_client_id="local",
        supabase_oauth_client_secret=secrets.token_urlsafe(),
    )
    owner = client_factory("owner")
    pid = owner.post("/api/v1/projects", json={"name": "Notes"}).json()["id"]
    return owner, pid, f"/api/v1/projects/{pid}/supabase"


def start(owner, url):
    response = owner.post(url, json={"project_ref": REF})
    assert response.status_code == 200, response.text
    query = parse_qs(urlsplit(response.json()["authorize_url"]).query)
    assert query["project_ref"] == [REF]
    return query["state"][0]


def finish(owner, state, **params):
    return owner.get(CALLBACK, params={"state": state, **params}, follow_redirects=False)


@pytest.mark.parametrize("picker", [False, True])
def test_consent_worker_rotation_and_disconnect(
    picker, connection, tmp_path, monkeypatch, settings_override
):
    owner, pid, url = connection
    page = owner.get(url)
    assert "Connect Supabase" in page.text and "no-store" in page.headers["cache-control"]
    access, initial, rotated = (secrets.token_urlsafe() for _ in range(3))
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.url.path == "/v1/oauth/token":
            form = parse_qs(request.content.decode())
            first = form["grant_type"] == ["authorization_code"]
            if not first:
                assert form["refresh_token"] == [initial]
            return httpx.Response(
                200,
                json={
                    "token_type": "Bearer",
                    "access_token": access,
                    "refresh_token": initial if first else rotated,
                    "project_refs": [REF],
                    "scope": "storage:read projects:read database:read",
                },
            )
        assert request.method == "GET" and request.headers["authorization"] == f"Bearer {access}"
        if request.url.path.endswith("/storage/buckets"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/advisors/security"):
            return httpx.Response(200, json={"lints": []})
        return httpx.Response(200, json={"ref": REF})

    def local():
        return httpx.Client(base_url=watch.MANAGEMENT_API, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(provider, "_client", local)
    reader = watch.ManagementApiReader
    monkeypatch.setattr(watch, "ManagementApiReader", lambda token: reader(token, client=local()))
    if picker:
        response = owner.post(url, json={"project_ref": "choose-on-supabase"})
        query = parse_qs(urlsplit(response.json()["authorize_url"]).query)
        assert "project_ref" not in query
        state = query["state"][0]
    else:
        state = start(owner, url)
    result = finish(owner, state, code="test", project_ref="z" * 20)
    assert result.status_code == 303 and result.headers["location"] == url + "?result=connected"
    assert finish(owner, state, code="test").status_code == 403
    assert owner.post(url, json={"project_ref": REF}).status_code == 409
    assert REF in owner.get(url).text
    (path,) = tmp_path.iterdir()
    old = path.read_bytes()
    assert initial.encode() not in old and path.stat().st_mode & 0o077 == 0
    with transaction() as conn:
        row = conn.execute(sa.select(supabase_grants)).one()
        assert row.state_hash is None and initial not in repr(row)
        job = conn.execute(sa.select(job_table).where(job_table.c.kind == "supabase_watch")).one()
        assert job.project_id == pid
        assert row.generation not in repr(job) and initial not in repr(job)
        assert watch.enqueue_daily(conn, job.created_at) == 0
    assert len(worker.drain(kinds=["supabase_watch"])) == 1
    assert path.read_bytes() != old and rotated.encode() not in path.read_bytes()
    assert calls == [
        "/v1/oauth/token",
        f"/v1/projects/{REF}",
        "/v1/oauth/token",
        f"/v1/projects/{REF}/storage/buckets",
        f"/v1/projects/{REF}/advisors/security",
    ]
    assert "Last successful check" in owner.get(url).text
    settings_override(supabase_watch_enabled="false")
    paused = owner.get(url)
    assert paused.status_code == 200 and "Monitoring paused" in paused.text
    assert "Disconnect from Ari" in paused.text and 'data-paused="true"' in paused.text
    assert owner.post(url, json={"project_ref": REF}).status_code == 404
    assert owner.delete(url).status_code == 204
    assert owner.delete(url).status_code == 204
    assert owner.get(url).status_code == 404
    assert not path.exists()
    settings_override(supabase_watch_enabled="true")
    assert "skipped" in watch.check_project(pid)


def test_owner_session_expiry_and_denial(connection, client_factory, tmp_path):
    owner, pid, url = connection
    member = client_factory("member")
    add_member(owner.me["memberships"][0]["organization"]["id"], member.me["user"]["id"], "member")
    assert member.get(url).status_code == member.delete(url).status_code == 403
    assert member.post(url, json={"project_ref": REF}).status_code == 403
    assert client_factory("stranger").get(url).status_code == 404
    assert owner.post(url, json={"project_ref": "short"}).status_code == 422
    state = start(owner, url)
    assert finish(client_factory("owner"), state, error="denied").status_code == 403
    assert finish(owner, state, error="denied").headers["location"].endswith("result=cancelled")
    assert finish(owner, state, error="denied").status_code == 403
    state = start(owner, url)
    with transaction() as conn:
        conn.execute(supabase_grants.update().values(expires_at=utcnow() - timedelta(seconds=1)))
    assert finish(owner, state, error="denied").status_code == 403
    assert not list(tmp_path.iterdir())
    del owner.headers["X-CSRF-Token"]
    assert (
        owner.post(url, json={"project_ref": REF}).status_code
        == owner.delete(url).status_code
        == 403
    )


@pytest.mark.parametrize("reason", ["revoked", "owner_lost", "outage"])
def test_refresh_failures(connection, reason, tmp_path, monkeypatch):
    owner, pid, url = connection
    monkeypatch.setattr(provider, "exchange", lambda *_: secrets.token_urlsafe())
    assert finish(owner, start(owner, url), code="local").status_code == 303

    def refresh(*args):
        if reason == "owner_lost":
            pytest.fail("must not contact provider after owner removal")
        if reason == "outage":
            raise provider.ProviderError("sensitive detail")
        raise provider.Revoked("gone")

    monkeypatch.setattr(provider, "refresh", refresh)
    if reason == "owner_lost":
        with transaction() as conn:
            conn.execute(
                memberships.update()
                .where(memberships.c.user_id == owner.me["user"]["id"])
                .values(role="member")
            )
    result = watch.check_project(pid)
    with transaction() as conn:
        row = conn.execute(sa.select(supabase_watches)).one()
        assert "sensitive detail" not in row.last_detail
    if reason == "outage":
        assert "error" in result and list(tmp_path.iterdir())
    else:
        assert "skipped" in result and not list(tmp_path.iterdir())


def test_disconnect_during_exchange_wins(connection, tmp_path, monkeypatch):
    owner, pid, url = connection

    def cancel(*args):
        assert owner.delete(url).status_code == 204
        return secrets.token_urlsafe()

    monkeypatch.setattr(provider, "exchange", cancel)
    assert (
        finish(owner, start(owner, url), code="test").headers["location"].endswith("result=failed")
    )
    assert not list(tmp_path.iterdir())
    assert "skipped" in watch.check_project(pid)


def test_disabled_and_unconfigured(connection, settings_override):
    owner, _, url = connection
    settings_override(supabase_watch_enabled="false")
    assert owner.get(url).status_code == 404
    assert owner.post(url, json={"project_ref": REF}).status_code == 404
    assert owner.delete(url).status_code == 204
    settings_override(supabase_watch_enabled="true", supabase_grant_key="invalid")
    assert owner.post(url, json={"project_ref": REF}).status_code == 503


def test_project_purge_removes_grant_file(connection, tmp_path, monkeypatch):
    from backend.db import get_engine
    from backend.privacy import purge_project

    owner, pid, url = connection
    monkeypatch.setattr(provider, "exchange", lambda *_: secrets.token_urlsafe())
    assert finish(owner, start(owner, url), code="test").status_code == 303
    assert list(tmp_path.iterdir())
    result = purge_project(get_engine(), pid)
    assert result["supabase_grants"] == 1 and result["files_removed"] == 1
    assert not list(tmp_path.iterdir())


def test_replaced_watch_cannot_receive_stale_results(connection, monkeypatch):
    owner, pid, url = connection
    monkeypatch.setattr(provider, "exchange", lambda *_: secrets.token_urlsafe())
    assert finish(owner, start(owner, url), code="test").status_code == 303

    class Delayed:
        def read(self, ref):
            assert owner.delete(url).status_code == 204
            assert finish(owner, start(owner, url), code="test").status_code == 303
            return watch.Observation(frozenset({"old"}), frozenset(), frozenset())

    assert watch.check_project(pid, Delayed()) == {"skipped": "connection changed"}
    with transaction() as conn:
        assert conn.execute(sa.select(supabase_watches)).one().observation is None


def test_reconnect_replaces_daily_slot_without_reusing_old_job(connection, monkeypatch):
    owner, pid, url = connection
    monkeypatch.setattr(provider, "exchange", lambda *_: secrets.token_urlsafe())

    def connect():
        response = finish(owner, start(owner, url), code="test")
        assert response.headers["location"].endswith("result=connected")

    connect()
    assert owner.delete(url).status_code == 204
    connect()
    with transaction() as conn:
        queued = conn.execute(
            sa.select(job_table).where(job_table.c.kind == "supabase_watch")
        ).all()
        assert len(queued) == 2 and queued[0].dedupe_key != queued[1].dedupe_key
        assert watch.enqueue_daily(conn, utcnow() + timedelta(days=1)) == 1
        assert watch.enqueue_daily(conn, utcnow() + timedelta(days=1)) == 0
    refreshed = []

    def refresh(token, ref):
        refreshed.append(ref)
        raise provider.ProviderError("local outage")

    monkeypatch.setattr(provider, "refresh", refresh)
    assert len(worker.drain(max_jobs=2, kinds=["supabase_watch"])) == 2
    assert refreshed == [REF]


def test_full_queue_defers_only_that_project(connection, settings_override, monkeypatch):
    owner, pid, url = connection
    monkeypatch.setattr(provider, "exchange", lambda *_: secrets.token_urlsafe())
    settings_override(job_max_pending_per_project="1")
    with transaction() as conn:
        blocker, _ = jobs.enqueue(conn, "busy", {"project_id": pid}, project_id=pid)
    result = finish(owner, start(owner, url), code="test")
    assert result.headers["location"].endswith("result=connected")
    assert REF in owner.get(url).text
    other = owner.post("/api/v1/projects", json={"name": "other"}).json()["id"]
    with transaction() as conn:
        conn.execute(supabase_watches.insert().values(project_id=other, project_ref="b" * 20))
        assert watch.enqueue_daily(conn) == 1
        assert (
            conn.scalar(
                sa.select(job_table.c.project_id).where(job_table.c.kind == "supabase_watch")
            )
            == other
        )
        conn.execute(job_table.update().where(job_table.c.id == blocker).values(status="succeeded"))
        assert watch.enqueue_daily(conn) == 1
        assert watch.enqueue_daily(conn) == 0


def test_failed_grant_write_rolls_back_queued_check(connection, monkeypatch):
    from backend import supabase_oauth

    owner, _, url = connection
    monkeypatch.setattr(provider, "exchange", lambda *_: secrets.token_urlsafe())

    def full_disk(*args):
        raise OSError("no space")

    monkeypatch.setattr(supabase_oauth, "store", full_disk)
    assert (
        finish(owner, start(owner, url), code="test").headers["location"].endswith("result=failed")
    )
    with transaction() as conn:
        assert (
            conn.scalar(sa.select(job_table.c.id).where(job_table.c.kind == "supabase_watch"))
            is None
        )
        assert conn.scalar(sa.select(supabase_watches.c.project_id)) is None
        assert conn.scalar(sa.select(supabase_grants.c.project_id)) is None


@pytest.mark.parametrize("status", [403, 429, 503])
def test_watch_read_failure_and_recovery(connection, monkeypatch, status, caplog):
    owner, pid, url = connection
    monkeypatch.setattr(provider, "exchange", lambda *_: secrets.token_urlsafe())
    assert finish(owner, start(owner, url), code="test").status_code == 303
    monkeypatch.setattr(
        provider, "refresh", lambda *_: (secrets.token_urlsafe(), secrets.token_urlsafe())
    )

    def fail(*_):
        request = httpx.Request("GET", "https://example.invalid/private-fixture")
        httpx.Response(status, request=request).raise_for_status()

    monkeypatch.setattr(watch.ManagementApiReader, "read", fail)
    query = sa.select(job_table).where(job_table.c.kind == "supabase_watch")
    assert len(worker.drain(kinds=["supabase_watch"], max_jobs=1)) == 1
    with transaction() as conn:
        row = conn.execute(query).one()
        assert "private-fixture" not in str(row.last_error) + caplog.text
        assert (
            conn.scalar(
                sa.select(supabase_watches.c.last_status).where(
                    supabase_watches.c.project_id == pid
                )
            )
            == "read_failed"
        )
        assert row.attempts == 1
        if status == 403:
            assert row.status == "failed"
            return
        assert row.status == "queued" and row.run_after > row.updated_at
        conn.execute(
            job_table.update().where(job_table.c.id == row.id).values(run_after=sa.func.now())
        )
    monkeypatch.setattr(watch.ManagementApiReader, "read", lambda *_: watch.Observation())
    assert len(worker.drain(kinds=["supabase_watch"], max_jobs=1)) == 1
    with transaction() as conn:
        row = conn.execute(query).one()
        assert row.status == "succeeded" and row.attempts == 2


def test_refresh_outage_exhausts_retry_budget(connection, monkeypatch):
    owner, _, url = connection
    monkeypatch.setattr(provider, "exchange", lambda *_: secrets.token_urlsafe())
    assert finish(owner, start(owner, url), code="test").status_code == 303
    transport = httpx.MockTransport(lambda _: httpx.Response(503))
    monkeypatch.setattr(
        provider,
        "_client",
        lambda: httpx.Client(base_url="https://example.invalid", transport=transport),
    )
    for attempt, expected in enumerate(("queued", "queued", "dead"), 1):
        assert len(worker.drain(kinds=["supabase_watch"], max_jobs=1)) == 1
        with transaction() as conn:
            row = conn.execute(
                sa.select(job_table).where(job_table.c.kind == "supabase_watch")
            ).one()
            assert row.status == expected and row.attempts == attempt
            if expected == "queued":
                conn.execute(
                    job_table.update()
                    .where(job_table.c.id == row.id)
                    .values(run_after=sa.func.now())
                )


def test_owner_sees_current_risks_and_persistent_recovery_receipt(connection, monkeypatch):
    owner, pid, url = connection
    monkeypatch.setattr(provider, "exchange", lambda *_: secrets.token_urlsafe())
    assert finish(owner, start(owner, url), code="test").status_code == 303
    assert "Last successful check" not in owner.get(url).text

    class Reader:
        current = watch.Observation(frozenset({"<invoices>"}), frozenset({"public.orders"}))

        def read(self, ref):
            if self.current is None:
                raise RuntimeError("unavailable")
            return self.current

    reader = Reader()
    watch.check_project(pid, reader)
    page = owner.get(url).text
    assert "Warnings (2)" in page and "&lt;invoices&gt;" in page
    assert "<invoices>" not in page and "Most recent change" not in page
    reader.current = None
    watch.check_project(pid, reader)
    page = owner.get(url).text
    assert "out of date" in page and "Most recent change" not in page
    reader.current = watch.Observation()
    for _ in range(2):
        watch.check_project(pid, reader)
        page = owner.get(url).text
        assert "0 new · 2 no longer reported" in page
        assert "&lt;invoices&gt; is no longer listed as public" in page
        assert "no longer flags missing row security on public.orders" in page
        assert "does not prove" in page
    reader.current = watch.Observation(frozenset({"insurance"}))
    watch.check_project(pid, reader)
    page = owner.get(url).text
    assert "1 new · 0 no longer reported" in page and "insurance is public" in page
    assert "invoices" not in page
    assert "New warning for insurance" not in page
    assert owner.delete(url).status_code == 204
    assert "insurance" not in owner.get(url).text


@pytest.mark.parametrize("state", ["fresh", "shared", "link", "missing_mount"])
def test_private_volume_setup(tmp_path, settings_override, state):
    from backend.supabase_oauth import vault

    root = tmp_path / "grants"
    if state == "shared":
        root.mkdir()
        root.chmod(0o755)
    elif state == "link":
        root.symlink_to(tmp_path, target_is_directory=True)
    elif state == "missing_mount":
        root = tmp_path / "missing" / "grants"
    settings_override(
        supabase_grant_dir=str(root), supabase_grant_key=Fernet.generate_key().decode()
    )
    if state == "fresh":
        assert vault()[0] == vault()[0] == root
        assert root.stat().st_mode & 0o777 == 0o700
    else:
        with pytest.raises(provider.ProviderError):
            vault()
        if state == "missing_mount":
            assert not root.parent.exists()


@pytest.mark.parametrize("refs", [None, [], [REF, "b" * 20], ["../wrong"], [None]])
def test_picker_refuses_ambiguous_grants_without_saving_or_scheduling(
    connection, tmp_path, monkeypatch, refs
):
    owner, pid, url = connection
    requests = []

    def respond(request):
        requests.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "token_type": "Bearer",
                "access_token": secrets.token_urlsafe(),
                "refresh_token": secrets.token_urlsafe(),
                "project_refs": refs,
                "scope": "storage:read projects:read database:read",
            },
        )

    monkeypatch.setattr(
        provider,
        "_client",
        lambda: httpx.Client(base_url=watch.MANAGEMENT_API, transport=httpx.MockTransport(respond)),
    )
    response = owner.post(url, json={"project_ref": "choose-on-supabase"})
    state = parse_qs(urlsplit(response.json()["authorize_url"]).query)["state"][0]
    result = finish(owner, state, code="local", project_ref=REF)
    assert result.headers["location"] == url + "?result=failed"
    assert requests == ["/v1/oauth/token"]
    assert not list(tmp_path.iterdir())
    with transaction() as conn:
        for table in (supabase_grants, supabase_watches, job_table):
            assert (
                conn.scalar(
                    sa.select(sa.func.count()).select_from(table).where(table.c.project_id == pid)
                )
                == 0
            )
