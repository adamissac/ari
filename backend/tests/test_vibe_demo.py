"""End-to-end demo on a Lovable-style app (examples/vibe-notes-supabase, four planted holes).

Through the real API, worker and Postgres: connect the repository, approve the sandbox scope,
run the assessment (no model may be called: the app has no server routes, so the static Supabase
checks run). Then draft each fix, prove it on a throwaway database made on the test Postgres
(our own sample's SQL only), and render the pull request Ari would open. GitHub is not called.

Set ``VIBE_DEMO_REPORT=<path>`` to also write the two-minute report.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import conftest
import httpx
import psycopg
import sqlalchemy as sa
from conftest import _admin_engine
from helpers import add_member

from backend import llm, worker

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "vibe-notes-supabase"
HEAD = "d" * 40


def _throwaway_db() -> tuple[str, str]:
    name = f"vibe_{uuid.uuid4().hex[:12]}"
    with _admin_engine().connect() as c:
        c.execute(sa.text(f'CREATE DATABASE "{name}"'))
    url = sa.engine.make_url(conftest._ADMIN_URL).set(drivername="postgresql", database=name)
    return name, url.render_as_string(hide_password=False)


def _drop(name: str) -> None:
    with _admin_engine().connect() as c:
        c.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def _stand_in():
    """The sample's local Supabase stand-in (demo only; it lives beside the sample app)."""
    if "local_supabase" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "local_supabase", SAMPLE / "local_supabase.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules["local_supabase"] = module
        spec.loader.exec_module(module)
    return sys.modules["local_supabase"]


def _live_check(running, person):
    from security_agents.checks.live_supabase import discover, probe, verify_ownership

    with httpx.Client(timeout=10) as c:
        site = verify_ownership(c, running.site_url, running.token, allow_loopback=True)
        cfg = discover(c, site, allow_loopback=True)
        return probe(c, site, cfg, test_user=(person.email, person.password))


def test_a_lovable_style_app_from_connect_to_proven_fix_pr(
    client_factory, settings_override, monkeypatch, tmp_path
):
    from security_agents.checks.supabase_fix import (
        draft_policy_fix,
        draft_rls_fix,
        prove_policy_fix,
        prove_rls_fix,
    )
    from security_agents.checks.supabase_pr import render_fix_pr
    from security_agents.checks.supabase_static import scan

    app = tmp_path / "app"
    shutil.copytree(SAMPLE, app, ignore=shutil.ignore_patterns("DEMO_REPORT.md"))
    monkeypatch.setenv("SECURITY_AGENTS_TARGET_DIR", str(app))
    monkeypatch.setenv("SECURITY_AGENTS_WORKDIR", str(tmp_path / "w"))
    settings_override(
        orchestrator_factory="security_agents.api:build_orchestrator", security_sandbox="local-dev"
    )

    def no_model() -> None:
        raise AssertionError("no model may be called for a static-only assessment")

    llm.TRANSPORT_OVERRIDE = no_model
    started = datetime.now(UTC)

    # 0. The live site, as deployed: the outside-in check, before anything is fixed.
    ls = _stand_in()
    live_db, live_dsn = _throwaway_db()
    running = ls.start(live_dsn, app)
    try:
        live_before = _live_check(running, ls.PEOPLE[0])
        assert live_before.headline().startswith(
            "A stranger could read 3 users' emails from public.profiles"
        ), live_before.headline()
        notes = next(t for t in live_before.tables if t.table == "notes")
        assert (notes.stranger_rows, notes.stranger_write) == (6, "changed")
        assert live_before.buckets[0].public is True
    except BaseException:
        running.stop()
        _drop(live_db)
        raise

    # 1. Connect: project, repository, sandbox scope approved by a second owner.
    alice, bob = client_factory("alice"), client_factory("bob")
    add_member(alice.me["memberships"][0]["organization"]["id"], bob.me["user"]["id"])
    pid = alice.post("/api/v1/projects", json={"name": "vibe-notes"}).json()["id"]
    rid = alice.post(
        f"/api/v1/projects/{pid}/repositories", json={"full_name": "demo/vibe-notes"}
    ).json()["id"]
    sid = alice.post(
        f"/api/v1/projects/{pid}/scopes",
        json={
            "name": "sandbox",
            "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            "targets": [
                {"kind": "sandbox_build", "repo_id": rid, "build_recipe_ref": "build_recipe.json"}
            ],
            "allowed_check_categories": ["access_control.authentication"],
        },
    ).json()["id"]
    assert bob.post(f"/api/v1/scopes/{sid}/approve").status_code == 200

    # 2. Scan.
    asm = alice.post(
        f"/api/v1/projects/{pid}/assessments",
        json={"scope_id": sid, "repo_id": rid, "commit_sha": HEAD},
    ).json()["assessment"]["id"]
    worker.drain(kinds=["run_assessment"])
    detail = alice.get(f"/api/v1/assessments/{asm}").json()
    assert detail["assessment"]["state"] == "COMPLETED", detail["assessment"]
    findings = [
        alice.get(f"/api/v1/findings/{f['id']}").json()["finding"] for f in detail["findings"]
    ]
    titles = sorted(f["title"] for f in findings)
    assert titles == [
        "A policy lets any user change rows in public.profiles",
        "Row-level security is off for public.notes",
        "Storage bucket 'invoices' looks public",
        "The Supabase service-role key is exposed to the browser as VITE_SUPABASE_SERVICE_ROLE_KEY",
    ], titles
    assert all(f["status"] == "hypothesis" for f in findings)  # flagged, never "confirmed"

    # The live result links each exposed table or bucket to the finding with Ari's drafted fix.
    from backend import live_check
    from backend.db import transaction

    with transaction() as conn:
        links = live_check.fix_links(conn, pid, live_before.to_json())
    assert {link["subject"]: link["title"] for link in links} == {
        "public.notes": "Row-level security is off for public.notes",
        "public.profiles": "A policy lets any user change rows in public.profiles",
        "invoices": "Storage bucket 'invoices' looks public",
    }

    # 3. Draft and prove each database fix on a throwaway copy.
    fixes = []
    for kind, table, draft, prove in (
        ("rls", "public.notes", draft_rls_fix, prove_rls_fix),
        ("policy", "public.profiles", draft_policy_fix, prove_policy_fix),
    ):
        fix = draft(app, table)
        assert not hasattr(fix, "reason"), fix
        name, dsn = _throwaway_db()
        try:
            proof = prove(dsn, app, fix)
        finally:
            _drop(name)
        assert proof.proven, (kind, proof.problems)
        fixes.append((fix, proof))

    # 4. The pull request Ari would open, and the re-check once it is merged.
    pr = render_fix_pr(fixes, head_sha=HEAD)
    assert pr is not None and len(pr.files) == 2
    assert len({path.split("/")[-1][:14] for path in pr.files}) == 2  # one timestamp each
    for path, sql in pr.files.items():
        (app / path).write_text(sql, encoding="utf-8")
    left = sorted(e.kind for e in scan(app).exposures)
    assert left == ["public_bucket", "service_role_in_client"]  # needs a person, see report

    # 5. The same live check after the PR's migrations reach the live database.
    try:
        with psycopg.connect(live_dsn, autocommit=True) as conn:
            for sql in pr.files.values():
                conn.execute(sql)
        live_after = _live_check(running, ls.PEOPLE[0])
    finally:
        running.stop()
        _drop(live_db)
    after = {t.table: t for t in live_after.tables}
    assert (after["notes"].stranger_rows, after["notes"].user_other_rows) == (0, 0)
    assert after["profiles"].stranger_write == "blocked"
    assert after["profiles"].user_write_other == "blocked"
    # Honest: public profile reads were kept on purpose, so the emails in them still leak.
    assert after["profiles"].stranger_rows == 3

    out = os.environ.get("VIBE_DEMO_REPORT")
    if out:
        Path(out).write_text(
            _report(
                findings, fixes, pr, left, live_before, live_after, datetime.now(UTC) - started
            ),
            encoding="utf-8",
        )


PLAIN = {
    "public_bucket": "the public invoices bucket",
    "service_role_in_client": "the service-role key in the browser",
}


def _live_rows(rep) -> str:
    def n(v):
        return "no" if v in (None, 0) else str(v)

    rows = [
        f"| `public.{t.table}` | {n(t.stranger_rows)} | {t.stranger_write} "
        f"| {n(t.user_other_rows)} | {t.user_write_other} |"
        for t in rep.tables
    ]
    rows += [
        f"| bucket `{b.bucket}` | lists {b.stranger_listed} files | "
        f"{'downloads them with no key' if b.public else 'cannot download'} | | |"
        for b in rep.buckets
    ]
    return "\n".join(rows)


def _report(findings, fixes, pr, left, live_before, live_after, took) -> str:
    profiles = next(t for t in live_before.tables if t.table == "profiles")
    sample = ", ".join(r.get("email", "") for r in profiles.stranger_sample)
    rows = "\n".join(
        f"| {f['title']} | `{f['evidence'][0]['path']}` line {f['evidence'][0]['span']['start_line']} |"
        for f in sorted(findings, key=lambda f: f["title"])
    )
    proof_rows = "\n".join(
        f"| `public.{fix.table}` | {p.before.get('anon_reads')} → {p.after.get('anon_reads')} "
        f"| {p.before.get('anon_updates')} → {p.after.get('anon_updates')} "
        f"| {p.before.get('alice_updates_bobs_rows')} → {p.after.get('alice_updates_bobs_rows')} "
        f"| {'yes' if p.after.get('alice_updates_own_rows') == 1 else 'no'} |"
        for fix, p in fixes
    )
    files = "\n\n".join(f"`{path}`\n\n```sql\n{sql}```" for path, sql in pr.files.items())
    return f"""# Demo: Ari on a typical AI-built Supabase app

**App:** `examples/vibe-notes-supabase`, a notes app laid out like a Lovable export (Vite + React +
Supabase), with four holes planted on purpose. **Run:** the real Ari API, worker and Postgres,
from connecting the repository to the fix pull request, in {took.total_seconds():.0f} s. No AI model
was called for this app; every result below comes from deterministic checks and executed SQL.
Regenerate with `VIBE_DEMO_REPORT=examples/vibe-notes-supabase/DEMO_REPORT.md uv run pytest
backend/tests/test_vibe_demo.py`.

## Headline: {live_before.headline()}

Ari loaded the running app the way any visitor does, took the Supabase address and public key
out of the JavaScript the site ships, and asked Supabase for data, first as a stranger with only
that key, then signed in as one test user looking at other users' rows. Nothing was guessed from
the code: these are the answers the live project gave. Emails Ari saw, redacted: {sample}.

| What | A stranger reads | A stranger's no-op write | A signed-in user reads others' | ...and writes others' |
|---|---|---|---|---|
{_live_rows(live_before)}

The app here is our own sample, served on this machine by a small stand-in for Supabase's REST,
auth and storage API that enforces the app's real Postgres policies (`local_supabase.py`). Ari
only runs this check on a site that holds the project's verification token at
`/.well-known/ari-verification.txt`, so it cannot be pointed at someone else's app. Writes are
no-ops: one visible row, one column set to the value it already has.

**Why this matters:** the profile emails are open because of a `select using (true)` policy.
Reading the code, that looks deliberate (public profiles), so neither Ari's static check nor
Supabase's advisor flags it. Only asking the live project shows that the open table holds
everyone's email address.

## 1. What Ari found in the code ({len(findings)} of 4 planted holes)

| Finding | Where |
|---|---|
{rows}

All four are labelled **Suspected**: found by reading the code, not yet tried against a live
database.

## 2. The fix, proven on a throwaway database

Ari applied the app's own migrations to an empty Postgres with Supabase's roles, added two test
users with one row each, and tried the same actions before and after its fix.

| Table | Stranger reads rows | Stranger changes rows | User changes another user's row | Owner can still change their own |
|---|---|---|---|---|
{proof_rows}

Strangers lose access; owners keep theirs. Public profile reads, which the app asked for, still
work.

## 3. The pull request Ari would open

**{pr.title}** (branch `{pr.branch}`)

{files}

The pull request was **rendered, not opened**: the demo has no GitHub repository, and opening a
real one needs the Ari GitHub App installed on it. Wiring these fixes into Ari's GitHub delivery
is the next step.

## 4. After the merge

A re-check of the app with both migrations applied finds no open table or open policy. Left for
a person, with the reason:

- **Service-role key in the browser** (`src/lib/admin.ts`): rotate the key in Supabase now and
  move the admin query to an Edge Function. No migration can fix a leaked key.
- **Public `invoices` bucket**: make it private and serve files through signed URLs. Ari does not
  change this itself, because it breaks any public file link the app already shares.

Still open after the fix: {", ".join(PLAIN[k] for k in left)}.

## 5. The live check again, after the migrations reach the live database

**{live_after.headline()}**

| What | A stranger reads | A stranger's no-op write | A signed-in user reads others' | ...and writes others' |
|---|---|---|---|---|
{_live_rows(live_after)}

Notes are closed to strangers and to other users, and nobody can change another person's
profile. The profile emails are still readable, because the fix kept public profile reads, which
the app asked for. The right fix is a product choice, so Ari reports it rather than guessing:
move `email` out of `profiles` (it is already in `auth.users`), or expose only public columns
through a view. The bucket stays public until a person makes it private.
"""
